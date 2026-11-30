"""Desktop entry point: python launcher.py."""
import asyncio
import json
import queue
import tempfile
import threading
import tkinter as tk
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tkinter import messagebox, ttk

import module_catalog
from control_bot import LogTail
from desktop_supervisor import Supervisor
from process_lock import InstanceRunning, instance_lock
from settings_store import CONFIG_DIR, DATA_DIR, ENV_FILE, LOGS_DIR, MODULES_DIR, _write, refresh, save_env

PREFERENCES = CONFIG_DIR / 'launcher.json'
LINKS = {'GitHub': 'https://github.com/dranik831', 'Сайт / Website': 'https://dranik-games.runs-on.dev',
         'Telegram': 'https://t.me/dranik_games'}
STATES = {
    'stopped': ('Остановлена', 'Stopped'), 'starting': ('Запускается', 'Starting'),
    'ready': ('В сети', 'Online'), 'stopping': ('Останавливается', 'Stopping'),
    'external': ('Запущена другим процессом', 'Running outside this launcher'),
    'retry': ('Ожидание перезапуска', 'Waiting to restart'), 'failed': ('Сбой запуска', 'Startup failed'),
}


class Launcher:
    def __init__(self, root):
        self.root = root
        self.config = refresh()
        try:
            prefs = json.loads(PREFERENCES.read_text('utf-8'))
            self.language = prefs.get('language', 'ru')
            self.theme = prefs.get('theme', 'dark')
        except (OSError, ValueError, AttributeError):
            self.language, self.theme = 'ru', 'dark'
        self.catalog = {}
        self.tasks = queue.Queue()
        self.results = queue.Queue()
        self.downloads = ThreadPoolExecutor(max_workers=1)
        self.catalog_busy = False
        self.state = 'stopped'
        self.exit_code = None
        self.busy = False
        self.closing = False
        self.log_tail = LogTail(LOGS_DIR / 'ada.log', 64 * 1024)
        self.output_tail = LogTail(LOGS_DIR / 'launcher-worker.log', 32 * 1024, raw=True)
        self.log_rows = []
        root.title('Ada Desktop')
        root.geometry('1030x710')
        root.minsize(770, 540)
        root.protocol('WM_DELETE_WINDOW', self.close)
        self.build()
        self.worker_thread = threading.Thread(target=self.worker, daemon=True)
        self.worker_thread.start()
        root.after(180, self.tick)

    def tr(self, ru, en):
        return en if self.language == 'en' else ru

    def worker(self):
        async def loop():
            with tempfile.TemporaryDirectory(prefix='ada-desktop-', dir=DATA_DIR) as tmp, \
                    (LOGS_DIR / 'launcher-worker.log').open('ab', buffering=0) as output:
                supervisor = Supervisor(Path(tmp) / 'port', output)
                while True:
                    try:
                        action = self.tasks.get_nowait()
                    except queue.Empty:
                        action = None
                    try:
                        if action == 'close':
                            await supervisor.action('stop')
                            return
                        if action:
                            await supervisor.action(action)
                        else:
                            await supervisor.tick()
                    except Exception as exc:
                        self.results.put(('error', str(exc)))
                        if action == 'close':
                            return
                    self.results.put(('state', (supervisor.state, supervisor.exit_code, bool(action))))
                    await asyncio.sleep(0.5)

        try:
            asyncio.run(loop())
        except Exception as exc:
            self.results.put(('error', str(exc)))
        finally:
            self.results.put(('closed', None))

    def build(self, selected=0):
        status = self.status.get() if hasattr(self, 'status') else ''
        for child in self.root.winfo_children():
            child.destroy()
        dark = self.theme != 'light'
        # Dranik Studio's CSS palette, with local system fonts for offline use.
        self.bg, self.surface, self.fg, self.muted, self.line = (
            ('#16161c', '#1e1e26', '#f1f0ec', '#a0a0ab', '#2b2b35') if dark else
            ('#faf9f7', '#ffffff', '#1b1b22', '#71717c', '#eae8e3'))
        pink, lilac, green = '#f5a8c7', '#b9ace9', '#a9e39a'
        hover = '#32303c' if dark else '#f1ecf7'
        self.root.configure(bg=self.bg)
        style = ttk.Style(self.root)
        style.theme_use('clam')
        style.configure('.', background=self.bg, foreground=self.fg, font=('Segoe UI', 10),
                        fieldbackground=self.surface, bordercolor=self.line,
                        lightcolor=self.line, darkcolor=self.line, selectbackground=lilac,
                        selectforeground='#1b1b22', insertcolor=self.fg, focuscolor=lilac)
        style.configure('TButton', padding=(14, 8), background=self.surface, borderwidth=1)
        style.map('TButton', background=[('disabled', self.bg), ('active', hover)],
                  foreground=[('disabled', self.muted)])
        style.configure('Primary.TButton', background=lilac, foreground='#1b1b22', bordercolor=lilac)
        style.map('Primary.TButton', background=[('disabled', self.bg), ('active', pink)])
        style.configure('TCheckbutton', indicatorbackground=self.surface, indicatorforeground='#1b1b22')
        style.map('TCheckbutton', background=[('active', hover)],
                  indicatorbackground=[('selected', lilac)])
        style.configure('TNotebook', borderwidth=0, tabmargins=(0, 0, 0, 8))
        style.configure('TNotebook.Tab', padding=(16, 9), borderwidth=0, background=self.bg, foreground=self.muted)
        style.map('TNotebook.Tab', background=[('selected', lilac), ('active', hover)],
                  foreground=[('selected', '#1b1b22'), ('active', self.fg)])
        style.configure('Title.TLabel', font=('Segoe UI Semibold', 24))
        style.configure('Heading.TLabel', font=('Segoe UI Semibold', 14))
        style.configure('Muted.TLabel', foreground=self.muted)
        style.configure('Card.TFrame', background=self.surface, borderwidth=1, relief='solid')
        style.configure('Card.TLabel', background=self.surface, font=('Segoe UI Semibold', 12))
        style.configure('CardMeta.TLabel', background=self.surface, foreground=self.muted)
        style.configure('Card.TCheckbutton', background=self.surface)
        header = ttk.Frame(self.root, padding=(24, 14))
        header.pack(fill='x')
        tk.Label(header, text='A', bg=lilac, fg='#1b1b22', font=('Segoe UI Semibold', 15), width=2).pack(side='left')
        ttk.Label(header, text='ada.desktop', style='Heading.TLabel').pack(side='left', padx=(10, 13))
        ttk.Label(header, text='dranik.studio', style='Muted.TLabel').pack(side='left')
        ttk.Button(header, text='⚙ ' + self.tr('Параметры', 'Preferences'), command=self.preferences).pack(side='right')
        accent = tk.Canvas(self.root, height=3, highlightthickness=0, bg=self.bg)
        accent.pack(fill='x', padx=24, pady=(0, 16))

        def draw_accent(event):
            accent.delete('all')
            stops = [accent.winfo_rgb(color) for color in (pink, lilac, green)]
            for index in range(96):
                segment, step = divmod(index, 48)
                rgb = tuple(round((a + (b - a) * step / 47) / 257)
                            for a, b in zip(stops[segment], stops[segment + 1]))
                accent.create_rectangle(index * event.width // 96, 0, (index + 1) * event.width // 96, 3,
                                        width=0, fill='#%02x%02x%02x' % rgb)

        accent.bind('<Configure>', draw_accent)
        self.tabs = ttk.Notebook(self.root)
        self.tabs.pack(fill='both', expand=True, padx=22, pady=(0, 10))
        self.status = tk.StringVar(value=status)
        ttk.Label(self.root, textvariable=self.status, style='Muted.TLabel', padding=(22, 4, 22, 10)).pack(fill='x')
        for title, build in ((self.tr('Управление', 'Control'), self.control_page),
                             (self.tr('Конфиг', 'Configuration'), self.config_page),
                             ('.env', self.env_page), (self.tr('Логи', 'Logs'), self.logs_page),
                             (self.tr('Модули', 'Modules'), self.modules_page)):
            page = ttk.Frame(self.tabs, padding=16)
            self.tabs.add(page, text=title)
            build(page)
        self.tabs.select(selected)
        self.root.bind_all('<MouseWheel>', self.scroll_panel)

    def scroll_panel(self, event):
        widget = event.widget
        if isinstance(widget, (tk.Text, ttk.Combobox)):
            return
        while widget is not None:
            if isinstance(widget, tk.Canvas):
                widget.yview_scroll(-1 if event.delta > 0 else 1, 'units')
                return 'break'
            widget = widget.master

    def preferences(self):
        dialog = tk.Toplevel(self.root)
        dialog.title(self.tr('Параметры', 'Preferences'))
        dialog.transient(self.root)
        panel = ttk.Frame(dialog, padding=20)
        panel.pack(fill='both', expand=True)
        theme = tk.StringVar(value=self.theme)
        lang = tk.StringVar(value=self.language)
        for label, variable, options in ((self.tr('Тема', 'Theme'), theme, ('dark', 'light')),
                                         (self.tr('Язык', 'Language'), lang, ('ru', 'en'))):
            ttk.Label(panel, text=label).pack(anchor='w')
            ttk.Combobox(panel, state='readonly', textvariable=variable, values=options).pack(fill='x', pady=(2, 10))
        links = ttk.Frame(panel)
        links.pack(fill='x', pady=8)
        for label, url in LINKS.items():
            ttk.Button(links, text=label, command=lambda url=url: webbrowser.open(url)).pack(side='left', padx=3)

        def save():
            if not self.confirm_discard():
                return
            _write(PREFERENCES, json.dumps({'theme': theme.get(), 'language': lang.get()}, indent=2) + '\n')
            current = self.tabs.index('current')
            self.theme, self.language = theme.get(), lang.get()
            dialog.destroy()
            self.build(current)

        ttk.Button(panel, text=self.tr('Сохранить', 'Save'), command=lambda: self.perform(save)).pack(anchor='e')

    def control_page(self, page):
        ttk.Label(page, text=self.tr('Состояние Ады', 'Ada status'), style='Muted.TLabel').pack(anchor='w')
        state = ttk.Frame(page)
        state.pack(fill='x', pady=(7, 20))
        self.state_dot = tk.Canvas(state, width=16, height=16, bg=self.bg, highlightthickness=0)
        self.state_dot.pack(side='left', padx=(0, 9))
        self.state_dot.create_oval(3, 3, 13, 13, width=0, tags='dot')
        self.process_status = ttk.Label(state, style='Title.TLabel')
        self.process_status.pack(side='left')
        buttons = ttk.Frame(page)
        buttons.pack(anchor='w')
        self.process_buttons = {}
        for action, label, style in (('start', self.tr('▶ Запустить', '▶ Start'), 'Primary.TButton'),
                                     ('stop', self.tr('■ Остановить', '■ Stop'), 'TButton'),
                                     ('restart', self.tr('↻ Перезапустить', '↻ Restart'), 'TButton')):
            button = ttk.Button(buttons, text=label, style=style, command=lambda action=action: self.process_action(action))
            button.pack(side='left', padx=(0, 8))
            self.process_buttons[action] = button
        self.render_state()

    def process_action(self, action):
        self.busy = True
        self.tasks.put(action)
        self.render_state()

    def render_state(self):
        text = self.tr(*STATES.get(self.state, STATES['starting']))
        if self.state in ('failed', 'retry') and self.exit_code is not None:
            text += f' · {self.tr("код выхода", "exit code")} {self.exit_code}'
        self.process_status.configure(text=text)
        colors = {'ready': '#69ad59', 'retry': '#ba8b37', 'starting': '#9e86db', 'failed': '#d5708e'}
        self.state_dot.itemconfigure('dot', fill=colors.get(self.state, self.muted))
        states = {'start': ('stopped', 'failed'), 'stop': ('ready', 'starting', 'retry'),
                  'restart': ('ready', 'starting', 'retry', 'failed')}
        for action, button in self.process_buttons.items():
            button.configure(state='normal' if not self.busy and self.state in states[action] else 'disabled')

    def scroller(self, page):
        frame = ttk.Frame(page)
        canvas = tk.Canvas(frame, bg=self.bg, highlightthickness=0)
        bar = ttk.Scrollbar(frame, orient='vertical', command=canvas.yview)
        body = ttk.Frame(canvas)
        window = canvas.create_window((0, 0), window=body, anchor='nw')
        body.bind('<Configure>', lambda _e: canvas.configure(scrollregion=canvas.bbox('all')))
        canvas.bind('<Configure>', lambda event: canvas.itemconfigure(window, width=event.width))
        canvas.configure(yscrollcommand=bar.set)
        canvas.pack(side='left', fill='both', expand=True)
        bar.pack(side='right', fill='y')
        frame.pack(fill='both', expand=True)
        return body

    def config_page(self, page):
        toolbar = ttk.Frame(page)
        toolbar.pack(fill='x', pady=(0, 12))
        ttk.Button(toolbar, text=self.tr('Сохранить', 'Save'), style='Primary.TButton',
                   command=lambda: self.perform(self.save_config)).pack(side='left')
        ttk.Button(toolbar, text=self.tr('Перечитать', 'Reload'), command=self.reload_config).pack(side='left', padx=8)
        self.config_body = self.scroller(page)
        self.config_filter = tk.StringVar()
        ttk.Label(toolbar, text=self.tr('Поиск', 'Search')).pack(side='left', padx=(12, 6))
        ttk.Entry(toolbar, textvariable=self.config_filter).pack(side='left', fill='x', expand=True)
        self.config_filter.trace_add('write', self.filter_settings)
        self.config_fields()

    def config_fields(self):
        for child in self.config_body.winfo_children():
            child.destroy()
        self.fields = {}
        self.setting_widgets = {}
        self.config_flags = {}
        body = self.config_body
        body.columnconfigure(1, weight=1)
        ttk.Label(body, text=self.tr('Модули', 'Modules'), style='Heading.TLabel').grid(row=0, column=0, sticky='w')
        row = 1
        for name in sorted(self.config['modules']):
            if not (MODULES_DIR / name / '__init__.py').is_file():
                continue
            value = tk.BooleanVar(value=self.config['modules'][name])
            self.config_flags[name] = value
            ttk.Checkbutton(body, text=name, variable=value,
                            command=lambda name=name, value=value: self.toggle(name, value.get())).grid(row=row, column=0, sticky='w')
            row += 1
        ttk.Label(body, text=self.tr('Настройки', 'Settings'), style='Heading.TLabel').grid(row=row, column=0, sticky='w', pady=(14, 4))
        for row, (key, value) in enumerate(self.config['settings'].items(), row + 1):
            label = ttk.Label(body, text=key)
            label.grid(row=row, column=0, sticky='w', padx=(0, 18), pady=3)
            if isinstance(value, bool):
                field = tk.BooleanVar(value=value)
                widget = ttk.Checkbutton(body, variable=field)
            else:
                field = tk.StringVar(value=', '.join(value) if isinstance(value, list) else value)
                widget = ttk.Entry(body, textvariable=field)
            self.fields[key] = (field, field.get())
            widget.grid(row=row, column=1, sticky='ew', padx=(0, 12), pady=3)
            self.setting_widgets[key] = (label, widget)
        self.filter_settings()

    def filter_settings(self, *_):
        query = self.config_filter.get().strip().casefold()
        for key, widgets in self.setting_widgets.items():
            for widget in widgets:
                if query in key.casefold():
                    widget.grid()
                else:
                    widget.grid_remove()

    def save_config(self):
        changes = {}
        for key, (field, initial) in self.fields.items():
            value = field.get()
            if value == initial:
                continue
            old = self.config['settings'][key]
            try:
                changes[key] = ([s.strip() for s in value.split(',') if s.strip()]
                                if isinstance(old, list) else type(old)(value))
            except ValueError as exc:
                raise ValueError(f'{key}: {exc}') from exc
        self.config = refresh({'settings': changes})
        self.config_fields()
        self.module_cards()
        self.saved()

    def reload_config(self):
        if self.config_dirty() and not self.discard():
            return
        def reload():
            self.config = refresh()
            self.config_fields()
            self.module_cards()
        self.perform(reload)

    def toggle(self, name, enabled):
        try:
            result = refresh({'modules': {name: enabled}})
            self.config['modules'] = result['modules']
            self.saved()
        except Exception as exc:
            self.error(str(exc))
        for flags in (self.config_flags, self.card_flags):
            if name in flags:
                flags[name].set(self.config['modules'][name])

    def text_area(self, page, **options):
        area = ttk.Frame(page)
        area.pack(fill='both', expand=True)
        text = tk.Text(area, bg=self.surface, fg=self.fg, insertbackground=self.fg,
                       selectbackground='#b9ace9', selectforeground='#1b1b22', padx=12, pady=10,
                       highlightthickness=1, highlightbackground=self.line, highlightcolor='#b9ace9',
                       font=('Consolas', 11), wrap='none', undo=True, relief='flat', **options)
        vertical = ttk.Scrollbar(area, command=text.yview)
        horizontal = ttk.Scrollbar(area, orient='horizontal', command=text.xview)
        text.configure(yscrollcommand=vertical.set, xscrollcommand=horizontal.set)
        text.grid(row=0, column=0, sticky='nsew')
        vertical.grid(row=0, column=1, sticky='ns')
        horizontal.grid(row=1, column=0, sticky='ew')
        area.rowconfigure(0, weight=1)
        area.columnconfigure(0, weight=1)
        return text

    def env_page(self, page):
        toolbar = ttk.Frame(page)
        toolbar.pack(fill='x', pady=(0, 10))
        self.reveal = ttk.Button(toolbar, text=self.tr('Показать .env', 'Show .env'), command=self.toggle_env)
        self.reveal.pack(side='left')
        self.env_save = ttk.Button(toolbar, text=self.tr('Сохранить', 'Save'), state='disabled',
                                   command=lambda: self.perform(self.save_env))
        self.env_save.pack(side='left', padx=8)
        self.env_text = self.text_area(page, state='disabled')
        self.env_original = None

    def toggle_env(self):
        if self.env_original is not None and self.env_dirty() and not self.discard():
            return
        def toggle():
            opening = self.env_original is None
            original = ENV_FILE.read_text('utf-8') if opening else None
            self.env_text.configure(state='normal')
            self.env_text.delete('1.0', 'end')
            self.env_text.insert('1.0', original or '')
            self.env_text.edit_reset()
            self.env_text.configure(state='normal' if opening else 'disabled')
            self.env_save.configure(state='normal' if opening else 'disabled')
            self.reveal.configure(text=self.tr('Скрыть .env', 'Hide .env') if opening else self.tr('Показать .env', 'Show .env'))
            self.env_original = original
        self.perform(toggle)

    def save_env(self):
        value = self.env_text.get('1.0', 'end-1c')
        save_env(value, self.env_original)
        self.env_original = value
        self.saved()

    def logs_page(self, page):
        bar = ttk.Frame(page)
        bar.pack(fill='x', pady=(0, 10))
        self.log_filter = tk.StringVar(value='ALL')
        picker = ttk.Combobox(bar, state='readonly', textvariable=self.log_filter,
                              values=('ALL', 'DEBUG', 'INFO', 'WARNING', 'ERROR', 'CRITICAL', 'STDERR'), width=13)
        picker.pack(side='left')
        picker.bind('<<ComboboxSelected>>', lambda _event: self.render_logs())
        ttk.Button(bar, text=self.tr('Очистить вид', 'Clear view'), command=self.clear_logs).pack(side='left', padx=8)
        self.logs = self.text_area(page, state='disabled')
        self.logs.tag_configure('WARNING', foreground='#b28221' if self.theme == 'light' else '#f0c46b')
        for level in ('ERROR', 'CRITICAL', 'STDERR'):
            self.logs.tag_configure(level, foreground='#d05c5c')
        self.render_logs()

    def clear_logs(self):
        self.log_rows.clear()
        self.render_logs()

    def render_logs(self):
        follow = self.logs.yview()[1] >= 0.99
        position = self.logs.yview()[0]
        self.logs.configure(state='normal')
        self.logs.delete('1.0', 'end')
        selected = self.log_filter.get()
        for level, line in self.log_rows:
            if selected in ('ALL', level):
                self.logs.insert('end', line + '\n', level)
        self.logs.configure(state='disabled')
        self.logs.see('end') if follow else self.logs.yview_moveto(position)

    def modules_page(self, page):
        ttk.Button(page, text=self.tr('↻ Обновить каталог GitHub', '↻ Refresh GitHub catalog'),
                   command=lambda: self.download('catalog', module_catalog.catalog)).pack(anchor='w', pady=(0, 10))
        self.module_body = self.scroller(page)
        self.module_cards()

    def module_cards(self):
        for child in self.module_body.winfo_children():
            child.destroy()
        self.card_flags = {}
        installed = {name for name in self.config['modules'] if (MODULES_DIR / name / '__init__.py').is_file()}
        if not (installed or self.catalog):
            ttk.Label(self.module_body, text=self.tr('Нет модулей', 'No modules'), style='Muted.TLabel').pack(anchor='w')
        for name in sorted(installed | self.catalog.keys()):
            row = ttk.Frame(self.module_body, padding=(14, 10), style='Card.TFrame')
            row.pack(fill='x', pady=(0, 6), padx=(0, 12))
            metadata = self.catalog.get(name, {})
            row.columnconfigure(0, weight=1)
            title = ttk.Label(row, text=metadata.get('title') or name, style='Card.TLabel')
            title.grid(row=0, column=0, sticky='w')
            if name in installed:
                value = tk.BooleanVar(value=self.config['modules'][name])
                self.card_flags[name] = value
                ttk.Checkbutton(row, text=self.tr('Включён', 'Enabled'), variable=value,
                                style='Card.TCheckbutton',
                                command=lambda name=name, value=value: self.toggle(name, value.get())).grid(row=0, column=1, sticky='e', padx=(10, 0))
            else:
                ttk.Button(row, text=self.tr('↓ Установить', '↓ Install'),
                           command=lambda name=name: self.install(name)).grid(row=0, column=1, sticky='e', padx=(10, 0))
            description = metadata.get('description', '')
            if description:
                ttk.Label(row, text=description, wraplength=475, style='CardMeta.TLabel').grid(row=1, column=0, columnspan=2, sticky='w', pady=(4, 0))

    def install(self, name):
        if messagebox.askyesno('GitHub', self.tr(f'Установить {name} из релиза автора?', f'Install {name} from the author’s release?'), parent=self.root):
            self.download('installed', lambda: module_catalog.install(name, self.catalog[name]))

    def download(self, kind, function):
        if self.catalog_busy:
            return
        self.catalog_busy = True
        self.status.set(self.tr('Загрузка с GitHub…', 'Downloading from GitHub…'))
        def run():
            try:
                self.results.put((kind, function()))
            except Exception as exc:
                self.results.put(('download_error', str(exc)))
        self.downloads.submit(run)

    def config_dirty(self):
        return any(field.get() != original for field, original in self.fields.values())

    def env_dirty(self):
        return self.env_original is not None and self.env_text.get('1.0', 'end-1c') != self.env_original

    def discard(self):
        return messagebox.askyesno('Ada Desktop', self.tr('Сбросить несохранённые изменения?', 'Discard unsaved changes?'), parent=self.root)

    def confirm_discard(self):
        return not (self.env_dirty() or self.config_dirty()) or self.discard()

    def saved(self):
        self.status.set(self.tr('Сохранено. Настройки процесса вступят в силу после перезапуска.',
                                'Saved. Process settings apply after restart.'))

    def error(self, text):
        messagebox.showerror('Ada Desktop', text, parent=self.root)

    def perform(self, function):
        try:
            function()
        except Exception as exc:
            self.error(str(exc))

    def tick(self):
        while not self.results.empty():
            kind, value = self.results.get_nowait()
            if kind == 'state':
                self.state, self.exit_code, finished = value
                if finished and not self.closing:
                    self.busy = False
                self.render_state()
            elif kind == 'closed':
                if self.closing:
                    self.root.destroy()
                    return
                self.busy = True
                self.render_state()
                self.status.set(self.tr('Супервизор остановлен', 'Supervisor stopped'))
            elif kind in ('catalog', 'installed', 'download_error'):
                self.catalog_busy = False
                self.status.set('')
                if kind == 'catalog':
                    self.catalog = value
                    self.module_cards()
                elif kind == 'installed':
                    self.perform(self.add_installed)
                else:
                    self.error(value)
            elif kind == 'error':
                self.error(value)
        try:
            rows = self.log_tail.read() + self.output_tail.read()
            if rows:
                self.log_rows = (self.log_rows + rows)[-1500:]
                self.render_logs()
        except OSError as exc:
            self.status.set(str(exc))
        self.root.after(350, self.tick)

    def add_installed(self):
        drafts = {key: field.get() for key, (field, initial) in self.fields.items() if field.get() != initial}
        self.config = refresh()
        self.config_fields()
        for key, value in drafts.items():
            self.fields[key][0].set(value)
        self.module_cards()
        self.status.set(self.tr('Модуль установлен и выключен.', 'Module installed and disabled.'))

    def close(self):
        if self.closing or not self.confirm_discard():
            return
        if self.catalog_busy:
            self.status.set(self.tr('Дождись завершения загрузки.', 'Wait for the download to finish.'))
            return
        self.downloads.shutdown(wait=False, cancel_futures=True)
        self.closing = True
        self.busy = True
        self.render_state()
        if not self.worker_thread.is_alive():
            self.root.destroy()
            return
        self.tasks.put('close')
        self.status.set(self.tr('Остановка Ады…', 'Stopping Ada…'))


def main():
    root = tk.Tk()
    try:
        with instance_lock(DATA_DIR / 'launcher.lock'):
            Launcher(root)
            root.mainloop()
    except InstanceRunning:
        messagebox.showinfo('Ada Desktop', 'Лаунчер уже открыт. / Launcher is already open.', parent=root)
        root.destroy()
    except Exception as exc:
        messagebox.showerror('Ada Desktop', str(exc), parent=root)
        root.destroy()


if __name__ == '__main__':
    main()
