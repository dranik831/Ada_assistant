"""Desktop entry point: python launcher.py."""
import asyncio
import json
import queue
import re
import runpy
import sys
import tempfile
import threading
import tkinter as tk
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tkinter import messagebox

import customtkinter as ctk

import module_catalog
import desktop_tray
from modules.control_bot import LogTail
from desktop_supervisor import Supervisor
from process_lock import InstanceRunning, instance_lock
from settings_store import (CONFIG_DIR, DATA_DIR, ENV_FILE, LOGS_DIR, MODULES_DIR,
                            _write, env_editor_text, refresh, save_env)

PREFERENCES = CONFIG_DIR / 'launcher.json'
PINK, LILAC, GREEN = '#f5a8c7', '#b9ace9', '#a9e39a'
INK = '#1b1b22'
LINKS = {'GitHub': 'https://github.com/dranik831', 'Сайт / Website': 'https://dranik-studio.runs-on.dev',
         'Telegram': 'https://t.me/dranik_games'}
STATES = {
    'stopped': ('Остановлена', 'Stopped'), 'starting': ('Запускается', 'Starting'),
    'ready': ('В сети', 'Online'), 'stopping': ('Останавливается', 'Stopping'),
    'external': ('Запущена другим процессом', 'Running outside this launcher'),
    'retry': ('Ожидание перезапуска', 'Waiting to restart'), 'failed': ('Сбой запуска', 'Startup failed'),
}


class Launcher:
    def __init__(self, root, *, start_hidden=False):
        self.root = root
        if start_hidden:
            root.withdraw()
        self.config = refresh()
        self.pet = None
        try:
            prefs = json.loads(PREFERENCES.read_text('utf-8'))
            self.language = prefs.get('language', 'ru')
            self.theme = prefs.get('theme', 'dark')
            self.auto_start = prefs.get('auto_start') is True
            self.developer_mode = prefs.get('developer_mode') is True
        except (OSError, ValueError, AttributeError):
            self.language, self.theme = 'ru', 'dark'
            self.auto_start = False
            self.developer_mode = False
        self.catalog = {}
        self.store_window = None
        self.tasks = queue.Queue()
        self.results = queue.Queue()
        self.downloads = ThreadPoolExecutor(max_workers=1)
        self.catalog_busy = False
        self.state = 'stopped'
        self.exit_code = None
        self.busy = False
        self.closing = False
        self.tray = None
        self.log_tail = LogTail(LOGS_DIR / 'ada.log', 64 * 1024)
        self.output_tail = LogTail(LOGS_DIR / 'launcher-worker.log', 32 * 1024, raw=True)
        self.log_rows = []
        root.title('Ada Desktop')
        root.geometry('1030x710')
        root.minsize(770, 540)
        root.protocol('WM_DELETE_WINDOW', self.hide_window if sys.platform == 'win32' else self.close)
        self.build()
        self.perform(self.sync_pet)
        if sys.platform == 'win32':
            self.tray = desktop_tray.create_tray(lambda action: self.results.put(('tray', action)), self.tr)
            self.tray.run_detached()
        self.worker_thread = threading.Thread(target=self.worker, daemon=True)
        self.worker_thread.start()
        root.after(180, self.tick)
        if self.auto_start:
            self.process_action('start')

    def tr(self, ru, en):
        return en if self.language == 'en' else ru

    def sync_pet(self):
        if self.pet_enabled():
            if self.pet is None:
                from modules.pet import PetProcess

                self.pet = PetProcess()
            self.pet.start()
        elif self.pet is not None:
            self.pet.stop()

    def pet_enabled(self):
        return (sys.platform == 'win32' and self.config['modules'].get('pet')
                and (MODULES_DIR / 'pet' / '__init__.py').is_file())

    def restart_pet(self):
        if self.pet is not None:
            self.pet.stop()
        self.sync_pet()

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
        dark = self.theme != 'light'
        ctk.set_appearance_mode('dark' if dark else 'light')
        status = self.status.get() if hasattr(self, 'status') else ''
        for child in self.root.winfo_children():
            child.destroy()
        self.scroll_canvases = {}
        self.pet_fields = {}
        # Dranik Studio's CSS palette, with local system fonts for offline use.
        self.bg, self.surface, self.fg, self.muted, self.line = (
            ('#16161c', '#1e1e26', '#f1f0ec', '#a0a0ab', '#2b2b35') if dark else
            ('#faf9f7', '#ffffff', '#1b1b22', '#71717c', '#eae8e3'))
        self.hover = '#32303c' if dark else '#f1ecf7'
        self.root.configure(fg_color=self.bg)
        header = ctk.CTkFrame(self.root, fg_color='transparent')
        header.pack(fill='x', padx=24, pady=14)
        ctk.CTkLabel(header, text='A', width=34, height=34, corner_radius=9, fg_color=LILAC,
                     text_color=INK, font=('Segoe UI', 19, 'bold')).pack(side='left')
        self.label(header, 'ada.desktop', size=19, bold=True).pack(side='left', padx=(10, 13))
        self.label(header, 'dranik.studio', muted=True).pack(side='left')
        accent = tk.Canvas(self.root, height=3, highlightthickness=0, bg=self.bg)
        accent.pack(fill='x', padx=24, pady=(0, 16))

        def draw_accent(event):
            accent.delete('all')
            stops = [accent.winfo_rgb(color) for color in (PINK, LILAC, GREEN)]
            for index in range(96):
                segment, step = divmod(index, 48)
                rgb = tuple(round((a + (b - a) * step / 47) / 257)
                            for a, b in zip(stops[segment], stops[segment + 1]))
                accent.create_rectangle(index * event.width // 96, 0, (index + 1) * event.width // 96, 3,
                                        width=0, fill='#%02x%02x%02x' % rgb)

        accent.bind('<Configure>', draw_accent)
        self.tabs = ctk.CTkTabview(self.root, fg_color=self.bg, anchor='nw', text_color=self.fg,
                                   segmented_button_fg_color=self.surface,
                                   segmented_button_selected_color=self.hover,
                                   segmented_button_selected_hover_color=self.hover,
                                   segmented_button_unselected_color=self.surface,
                                   segmented_button_unselected_hover_color=self.hover)
        self.tabs.pack(fill='both', expand=True, padx=24, pady=(0, 10))
        self.status = tk.StringVar(value=status)
        self.label(self.root, '', textvariable=self.status, muted=True, anchor='w').pack(fill='x', padx=24, pady=(0, 8))
        pages = ((self.tr('Управление', 'Control'), self.control_page),
                 (self.tr('Конфиг', 'Configuration'), self.config_page),
                 ('.env', self.env_page), (self.tr('Логи', 'Logs'), self.logs_page),
                 (self.tr('Модули', 'Modules'), self.modules_page),
                  (self.tr('Настройки', 'Settings'), self.preferences_page))
        if self.developer_mode:
            pages += ((self.tr('Для разработчика', 'Developer'), self.developer_page),)
        self.tab_names = [title for title, _ in pages]
        for title, build in pages:
            page = ctk.CTkFrame(self.tabs.add(title), fg_color='transparent')
            page.pack(fill='both', expand=True, pady=(12, 0))
            build(page)
        self.tabs.set(self.tab_names[selected])
        self.root.bind('<Control-Tab>', lambda _event: self.cycle_tab(1))
        self.root.bind('<Control-Shift-Tab>', lambda _event: self.cycle_tab(-1))
        self.root.bind('<MouseWheel>', self.scroll_panel)
        self.root.bind('<Button-4>', self.scroll_panel)
        self.root.bind('<Button-5>', self.scroll_panel)

    def cycle_tab(self, step):
        index = self.tab_names.index(self.tabs.get())
        self.tabs.set(self.tab_names[(index + step) % len(self.tab_names)])

    def label(self, parent, text, *, size=14, bold=False, muted=False, **options):
        return ctk.CTkLabel(parent, text=text, text_color=self.muted if muted else self.fg,
                            font=('Segoe UI', size, 'bold' if bold else 'normal'), **options)

    def button(self, parent, text, command, *, primary=False, **options):
        return ctk.CTkButton(parent, text=text, command=command, width=0, height=36, corner_radius=13,
                             border_width=0 if primary else 1, border_color=self.line,
                             fg_color=LILAC if primary else self.surface,
                             hover_color=PINK if primary else self.hover,
                             text_color=INK if primary else self.fg,
                             text_color_disabled='#50475a' if primary else self.muted,
                             font=('Segoe UI', 14, 'bold' if primary else 'normal'), **options)

    def menu(self, parent, variable, values, **options):
        return ctk.CTkOptionMenu(parent, variable=variable, values=list(values), fg_color=self.surface,
                                 button_color=self.hover, button_hover_color=self.line, text_color=self.fg,
                                 dropdown_fg_color=self.surface, dropdown_hover_color=self.hover,
                                 dropdown_text_color=self.fg, height=34, corner_radius=10, **options)

    def switch(self, parent, variable, text='', command=None):
        return ctk.CTkSwitch(parent, text=text, variable=variable, command=command, width=42,
                             switch_width=38, switch_height=20, text_color=self.fg,
                             fg_color=self.muted, progress_color=LILAC,
                             button_color='#ffffff', button_hover_color=PINK)

    def scroll_panel(self, event):
        widget = event.widget
        while widget is not None:
            if isinstance(widget, ctk.CTkScrollbar) and event.num not in (4, 5):
                # CustomTkinter already forwards MouseWheel on the scrollbar.
                return
            canvas = self.scroll_canvases.get(widget)
            if canvas is not None:
                up = event.num == 4 or (event.num != 5 and event.delta > 0)
                canvas.yview_scroll(-3 if up else 3, 'units')
                return 'break'
            widget = widget.master

    def preferences_page(self, page):
        panel = self.scroller(page)
        theme = tk.StringVar(value=self.theme)
        lang = tk.StringVar(value=self.language)
        for label, variable, options in ((self.tr('Тема', 'Theme'), theme, ('dark', 'light')),
                                         (self.tr('Язык', 'Language'), lang, ('ru', 'en'))):
            self.label(panel, label).pack(anchor='w')
            self.menu(panel, variable, options, width=180).pack(anchor='w', pady=(2, 10))

        def save():
            if not self.confirm_discard():
                return
            self.save_preferences(theme.get(), lang.get(), self.auto_start)
            current = self.tab_names.index(self.tabs.get())
            self.theme, self.language = theme.get(), lang.get()
            self.build(current)
            if self.tray is not None:
                self.tray.update_menu()

        self.button(panel, self.tr('Сохранить оформление', 'Save appearance'), lambda: self.perform(save), primary=True).pack(anchor='w')
        self.label(panel, self.tr('Запуск', 'Startup'), size=19, bold=True).pack(anchor='w', pady=(18, 4))
        auto_start = tk.BooleanVar(value=self.auto_start)

        def toggle_auto_start():
            desired = auto_start.get()
            def save_toggle():
                self.save_preferences(self.theme, self.language, desired)
                self.auto_start = desired
            self.perform(save_toggle)
            auto_start.set(self.auto_start)

        self.switch(panel, auto_start, self.tr('Запускать Аду автоматически при открытии приложения',
                                               'Start Ada automatically when the app opens'), toggle_auto_start).pack(anchor='w', pady=(0, 8))
        if sys.platform == 'win32':
            startup_label = tk.StringVar()

            def update_startup_label():
                startup_label.set(self.tr('Убрать из автозапуска', 'Remove from Windows startup') if desktop_tray.startup_enabled()
                                  else self.tr('Добавить в автозапуск', 'Add to Windows startup'))

            def toggle_startup():
                desktop_tray.set_startup(not desktop_tray.startup_enabled())
                update_startup_label()

            update_startup_label()
            self.button(panel, '', lambda: self.perform(toggle_startup), textvariable=startup_label).pack(anchor='w')
        mode = tk.BooleanVar(value=self.developer_mode)

        def toggle_developer_mode():
            desired = mode.get()
            if self.confirm_discard():
                self.save_preferences(self.theme, self.language, self.auto_start, developer_mode=desired)
                self.developer_mode = desired
                self.build(self.tab_names.index(self.tabs.get()))
            else:
                mode.set(self.developer_mode)

        self.switch(panel, mode, self.tr('Режим разработчика', 'Developer mode'),
                    lambda: self.perform(toggle_developer_mode)).pack(anchor='w', pady=(16, 0))
        links = ctk.CTkFrame(panel, fg_color='transparent')
        links.pack(fill='x', pady=(16, 8))
        for label, url in LINKS.items():
            self.button(links, label, lambda url=url: webbrowser.open(url)).pack(side='left', padx=3)
        self.button(panel, self.tr('Выйти из приложения', 'Exit application'), self.close).pack(anchor='w', pady=(8, 4))

    def save_preferences(self, theme, language, auto_start, *, developer_mode=None):
        prefs = {'theme': theme, 'language': language, 'auto_start': auto_start,
                 'developer_mode': self.developer_mode if developer_mode is None else developer_mode}
        _write(PREFERENCES, json.dumps(prefs, indent=2) + '\n')

    def developer_page(self, page):
        tabs = ctk.CTkTabview(page, fg_color=self.bg)
        tabs.pack(fill='both', expand=True)
        modules = tabs.add(self.tr('Модули', 'Modules'))
        app = tabs.add(self.tr('Приложение', 'Application'))
        self.button(app, self.tr('Папка настроек', 'Settings folder'),
                    lambda: self.perform(lambda: webbrowser.open(CONFIG_DIR.as_uri()))).pack(anchor='w', pady=6)
        self.button(app, self.tr('Папка журналов', 'Logs folder'),
                    lambda: self.perform(lambda: webbrowser.open(LOGS_DIR.as_uri()))).pack(anchor='w', pady=6)
        if (MODULES_DIR / 'pet' / '__init__.py').is_file():
            module_tabs = ctk.CTkTabview(modules, fg_color=self.bg)
            module_tabs.pack(fill='both', expand=True)
            self.pet_preferences_page(module_tabs.add('pet'))

    def pet_preferences_page(self, page):
        from modules.pet import preferences

        panel = self.scroller(page)
        values = preferences.load()
        labels = {'anchor_x': self.tr('Точка привязки X, px', 'Drag anchor X, px'),
                  'anchor_y': self.tr('Точка привязки Y, px', 'Drag anchor Y, px'),
                  'panel_offset_y': self.tr('Смещение полоски по Y, px', 'Text panel Y offset, px')}
        panel.columnconfigure(1, weight=1)
        for row, (key, value) in enumerate(values.items()):
            label = labels.get(key, self.tr(f'{key}: высота, px', f'{key}: height, px'))
            self.label(panel, label).grid(row=row, column=0, sticky='w', padx=(0, 16), pady=3)
            field = tk.StringVar(value=value)
            self.pet_fields[key] = (field, field.get())
            self.entry(panel, field).grid(row=row, column=1, sticky='w', pady=3)

        def save():
            changes = {}
            for key, (field, _) in self.pet_fields.items():
                try:
                    changes[key] = int(field.get())
                except ValueError:
                    raise ValueError(f'{key}: ' + self.tr('введите целое число', 'enter an integer')) from None
            preferences.save(changes)
            self.pet_fields = {key: (field, field.get()) for key, (field, _) in self.pet_fields.items()}
            self.status.set(self.tr('Настройки Пэта сохранены. Применятся после его перезапуска.',
                                    'Pet settings saved. They apply after restarting the pet.'))

        self.button(panel, self.tr('Сохранить', 'Save'), lambda: self.perform(save), primary=True).grid(
            row=len(values), column=0, sticky='w', pady=(12, 0))

    def hide_window(self):
        self.root.withdraw()

    def tray_action(self, action):
        if self.closing:
            return
        if action == 'show':
            self.root.deiconify()
            self.root.lift()
            self.root.focus_force()
        elif action == 'exit':
            if self.root.state() == 'withdrawn' and (self.config_dirty() or self.env_dirty() or self.pet_dirty()):
                self.tray_action('show')
            self.close()
        elif self.process_buttons[action].cget('state') == 'normal':
            self.process_action(action)

    def control_page(self, page):
        self.label(page, self.tr('Состояние Ады', 'Ada status'), muted=True).pack(anchor='w')
        state = ctk.CTkFrame(page, fg_color='transparent')
        state.pack(fill='x', pady=(7, 20))
        self.state_dot = ctk.CTkLabel(state, text='', width=10, height=10, corner_radius=5)
        self.state_dot.pack(side='left', padx=(0, 9))
        self.process_status = self.label(state, '', size=30, bold=True)
        self.process_status.pack(side='left')
        buttons = ctk.CTkFrame(page, fg_color='transparent')
        buttons.pack(anchor='w')
        self.process_buttons = {}
        for action, label in (('start', self.tr('▶ Запустить', '▶ Start')),
                              ('stop', self.tr('■ Остановить', '■ Stop')),
                              ('restart', self.tr('↻ Перезапустить', '↻ Restart'))):
            button = self.button(buttons, label, lambda action=action: self.process_action(action),
                                 primary=action == 'start')
            button.pack(side='left', padx=(0, 8))
            self.process_buttons[action] = button
        self.pet_restart_button = None
        if self.developer_mode:
            self.pet_restart_button = self.button(buttons, self.tr('Рестарт Пэта', 'Restart pet'),
                                                  lambda: self.perform(self.restart_pet))
            self.pet_restart_button.pack(side='left', padx=(0, 8))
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
        self.state_dot.configure(fg_color=colors.get(self.state, self.muted))
        states = {'start': ('stopped', 'failed'), 'stop': ('ready', 'starting', 'retry'),
                  'restart': ('ready', 'starting', 'retry', 'failed')}
        for action, button in self.process_buttons.items():
            button.configure(state='normal' if not self.busy and self.state in states[action] else 'disabled')
        if self.pet_restart_button is not None:
            self.pet_restart_button.configure(state='normal' if self.pet_enabled() and not self.closing else 'disabled')

    def scroller(self, page):
        frame = ctk.CTkFrame(page, fg_color='transparent')
        canvas = tk.Canvas(frame, bg=self.bg, highlightthickness=0, yscrollincrement=16)
        self.scroll_canvases[frame] = canvas
        bar = ctk.CTkScrollbar(frame, orientation='vertical', command=canvas.yview,
                               button_color=self.muted, button_hover_color=LILAC)
        body = ctk.CTkFrame(canvas, fg_color=self.bg)
        window = canvas.create_window((0, 0), window=body, anchor='nw')
        body.bind('<Configure>', lambda _e: canvas.configure(scrollregion=canvas.bbox('all')))
        canvas.bind('<Configure>', lambda event: canvas.itemconfigure(window, width=event.width))
        canvas.configure(yscrollcommand=bar.set)
        canvas.pack(side='left', fill='both', expand=True)
        bar.pack(side='right', fill='y')
        frame.pack(fill='both', expand=True)
        return body

    def config_page(self, page):
        toolbar = ctk.CTkFrame(page, fg_color='transparent')
        toolbar.pack(fill='x', pady=(0, 12))
        self.button(toolbar, self.tr('Сохранить', 'Save'), lambda: self.perform(self.save_config), primary=True).pack(side='left')
        self.button(toolbar, self.tr('Перечитать', 'Reload'), self.reload_config).pack(side='left', padx=8)
        self.config_body = self.scroller(page)
        self.config_filter = tk.StringVar()
        self.label(toolbar, self.tr('Поиск', 'Search'), muted=True).pack(side='left', padx=(12, 6))
        self.entry(toolbar, self.config_filter).pack(side='left', fill='x', expand=True)
        self.config_filter.trace_add('write', self.filter_settings)
        self.config_fields()

    def entry(self, parent, variable):
        entry = ctk.CTkEntry(parent, textvariable=variable, fg_color=self.surface, text_color=self.fg,
                             border_color=self.line, border_width=1, corner_radius=10, height=34)
        self.bind_text_editing(entry._entry)
        return entry

    def bind_text_editing(self, widget):
        multiline = isinstance(widget, tk.Text)

        def editable():
            return str(widget.cget('state')) == 'normal'

        def has_selection():
            return bool(widget.tag_ranges('sel')) if multiline else widget.selection_present()

        def select_all():
            if multiline:
                widget.tag_add('sel', '1.0', 'end-1c')
            else:
                widget.selection_range(0, 'end')

        def delete_word():
            if editable():
                if has_selection():
                    widget.delete('sel.first', 'sel.last')
                else:
                    before = widget.get('1.0', 'insert') if multiline else widget.get()[:widget.index('insert')]
                    word = re.search(r'(?:\w+|[^\w\s]+)\s*$|\s+$', before)
                    if word:
                        start = f'insert - {len(word[0])} chars' if multiline else word.start()
                        widget.delete(start, 'insert')
            return 'break'

        actions = {
            'x': (self.tr('Вырезать', 'Cut'), '<<Cut>>'),
            'c': (self.tr('Копировать', 'Copy'), '<<Copy>>'),
            'v': (self.tr('Вставить', 'Paste'), '<<Paste>>'),
            'a': (self.tr('Выделить всё', 'Select all'), None),
        }
        if multiline:
            actions.update({'z': (self.tr('Отменить', 'Undo'), '<<Undo>>'),
                            'y': (self.tr('Повторить', 'Redo'), '<<Redo>>')})
        menu = tk.Menu(widget, tearoff=False)

        def edit(key):
            if key == 'a':
                select_all()
            elif key == 'c' or editable():
                widget.event_generate(actions[key][1])
            return 'break'

        for key, (label, _) in actions.items():
            menu.add_command(label=label, accelerator=f'Ctrl+{key.upper()}', command=lambda key=key: edit(key))

        def popup(event):
            widget.focus_set()
            selected = has_selection()
            for index, key in enumerate(actions):
                enabled = key == 'a' or (key == 'c' and selected) or (
                    editable() and key != 'c' and (key != 'x' or selected)
                )
                menu.entryconfigure(index, state='normal' if enabled else 'disabled')
            try:
                menu.tk_popup(event.x_root, event.y_root)
            finally:
                menu.grab_release()
            return 'break'

        def shortcut(event):
            key = chr(event.keycode).lower() if sys.platform == 'win32' and 65 <= event.keycode <= 90 else event.keysym.lower()
            if key in actions:
                return edit(key)

        widget.bind('<Control-KeyPress>', shortcut)
        widget.bind('<Control-BackSpace>', lambda event: delete_word())
        widget.bind('<Button-3>', popup)

    def config_fields(self):
        for child in self.config_body.winfo_children():
            child.destroy()
        self.fields = {}
        self.setting_widgets = {}
        self.config_flags = {}
        body = self.config_body
        body.columnconfigure(1, weight=1)
        self.label(body, self.tr('Модули', 'Modules'), size=19, bold=True).grid(row=0, column=0, sticky='w')
        row = 1
        for name in sorted(self.config['modules']):
            if not (MODULES_DIR / name / '__init__.py').is_file():
                continue
            value = tk.BooleanVar(value=self.config['modules'][name])
            self.config_flags[name] = value
            self.switch(body, value, name, lambda name=name, value=value: self.toggle(name, value.get())).grid(row=row, column=0, sticky='w', pady=2)
            row += 1
        self.label(body, self.tr('Настройки', 'Settings'), size=19, bold=True).grid(row=row, column=0, sticky='w', pady=(14, 4))
        for row, (key, value) in enumerate(self.config['settings'].items(), row + 1):
            label = self.label(body, key)
            label.grid(row=row, column=0, sticky='w', padx=(0, 18), pady=3)
            if isinstance(value, bool):
                field = tk.BooleanVar(value=value)
                widget = self.switch(body, field)
            else:
                field = tk.StringVar(value=', '.join(value) if isinstance(value, list) else value)
                widget = self.entry(body, field)
            self.fields[key] = (field, field.get())
            widget.grid(row=row, column=1, sticky='w' if isinstance(value, bool) else 'ew', padx=(0, 12), pady=3)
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
            self.sync_pet()
            self.config_fields()
            self.module_cards()
            if self.env_original is not None and not self.env_dirty():
                self.load_env_editor(ENV_FILE.read_text('utf-8'))
        self.perform(reload)

    def toggle(self, name, enabled):
        try:
            if self.confirm_discard():
                self.config = refresh({'modules': {name: enabled}})
                if name == 'pet':
                    self.sync_pet()
                self.config_fields()
                self.module_cards()
                if self.env_original is not None:
                    self.load_env_editor(ENV_FILE.read_text('utf-8'))
                self.saved()
        except Exception as exc:
            self.error(str(exc))
        for flags in (self.config_flags, self.card_flags):
            if name in flags:
                flags[name].set(self.config['modules'][name])

    def text_area(self, page, **options):
        text = ctk.CTkTextbox(page, fg_color=self.surface, text_color=self.fg, padx=8, pady=6,
                              corner_radius=16, border_width=1, border_color=self.line,
                              scrollbar_button_color=self.muted, scrollbar_button_hover_color=LILAC,
                              font=('Consolas', 15), wrap='none', undo=True, **options)
        self.bind_text_editing(text._textbox)
        text.pack(fill='both', expand=True)
        return text

    def env_page(self, page):
        toolbar = ctk.CTkFrame(page, fg_color='transparent')
        toolbar.pack(fill='x', pady=(0, 10))
        self.reveal = self.button(toolbar, self.tr('Показать .env', 'Show .env'), self.toggle_env)
        self.reveal.pack(side='left')
        self.env_save = self.button(toolbar, self.tr('Сохранить', 'Save'), lambda: self.perform(self.save_env),
                                    primary=True, state='disabled')
        self.env_save.pack(side='left', padx=8)
        self.env_text = self.text_area(page, state='disabled')
        self.env_original = None

    def toggle_env(self):
        if self.env_original is not None and self.env_dirty() and not self.discard():
            return
        def toggle():
            self.load_env_editor(ENV_FILE.read_text('utf-8') if self.env_original is None else None)
        self.perform(toggle)

    def load_env_editor(self, original):
        opening = original is not None
        self.env_original = original
        self.env_visible = env_editor_text(original) if opening else ''
        self.env_text.configure(state='normal')
        self.env_text.delete('1.0', 'end')
        self.env_text.insert('1.0', self.env_visible)
        self.env_text.edit_reset()
        self.env_text.configure(state='normal' if opening else 'disabled')
        self.env_save.configure(state='normal' if opening else 'disabled')
        self.reveal.configure(text=self.tr('Скрыть .env', 'Hide .env') if opening else self.tr('Показать .env', 'Show .env'))

    def save_env(self):
        value = self.env_text.get('1.0', 'end-1c')
        self.load_env_editor(save_env(value, self.env_original))
        self.saved()

    def logs_page(self, page):
        bar = ctk.CTkFrame(page, fg_color='transparent')
        bar.pack(fill='x', pady=(0, 10))
        self.log_filter = tk.StringVar(value='ALL')
        picker = self.menu(bar, self.log_filter, ('ALL', 'DEBUG', 'INFO', 'WARNING', 'ERROR', 'CRITICAL', 'STDERR'),
                           width=120, command=lambda _level: self.render_logs())
        picker.pack(side='left')
        self.button(bar, self.tr('Очистить вид', 'Clear view'), self.clear_logs).pack(side='left', padx=8)
        self.logs = self.text_area(page, state='disabled')
        self.logs.tag_config('WARNING', foreground='#886319' if self.theme == 'light' else '#f0c46b')
        for level in ('ERROR', 'CRITICAL', 'STDERR'):
            self.logs.tag_config(level, foreground='#aa3d61' if self.theme == 'light' else PINK)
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
        toolbar = ctk.CTkFrame(page, fg_color='transparent')
        toolbar.pack(fill='x', pady=(0, 10))
        self.label(toolbar, self.tr('Установленные модули', 'Installed modules'), size=19, bold=True).pack(side='left')
        self.button(toolbar, self.tr('Открыть магазин', 'Open module store'),
                    self.open_module_store, primary=True).pack(side='right')
        self.module_body = self.scroller(page)
        self.module_cards()

    def module_cards(self):
        for child in self.module_body.winfo_children():
            child.destroy()
        self.card_flags = {}
        installed = {name for name in self.config['modules'] if (MODULES_DIR / name / '__init__.py').is_file()}
        if not installed:
            self.label(self.module_body, self.tr('Нет модулей', 'No modules'), muted=True).pack(anchor='w')
        for name in sorted(installed):
            row = ctk.CTkFrame(self.module_body, fg_color=self.surface, border_color=self.line,
                               border_width=1, corner_radius=22)
            row.pack(fill='x', pady=(0, 6), padx=(0, 12))
            metadata = self.catalog.get(name, {})
            row.columnconfigure(0, weight=1)
            title = self.label(row, metadata.get('title') or name, size=16, bold=True, wraplength=460, justify='left')
            title.grid(row=0, column=0, sticky='w', padx=(16, 8), pady=10)
            value = tk.BooleanVar(value=self.config['modules'].get(name, False))
            self.card_flags[name] = value
            control = self.switch(row, value, self.tr('Включён', 'Enabled'),
                                  lambda name=name, value=value: self.toggle(name, value.get()))
            control.grid(row=0, column=1, sticky='e', padx=(0, 16), pady=10)
            description = metadata.get('description', '')
            if description:
                self.label(row, description, muted=True, wraplength=475, justify='left').grid(
                    row=1, column=0, columnspan=2, sticky='w', padx=16, pady=(0, 10))

    def open_module_store(self):
        if self.store_window is not None and self.store_window.winfo_exists():
            self.store_window.deiconify()
            self.store_window.lift()
            return
        window = ctk.CTkToplevel(self.root, fg_color=self.bg)
        self.store_window = window
        window.title(self.tr('Магазин модулей', 'Module store'))
        window.geometry('720x560')
        window.minsize(520, 400)
        window.protocol('WM_DELETE_WINDOW', window.withdraw)
        header = ctk.CTkFrame(window, fg_color='transparent')
        header.pack(fill='x', padx=20, pady=(18, 10))
        self.label(header, self.tr('Каталог модулей', 'Module catalog'), size=20, bold=True).pack(side='left')
        self.button(header, self.tr('Обновить каталог', 'Refresh catalog'),
                    lambda: self.download('catalog', module_catalog.catalog)).pack(side='right')
        self.store_body = self.scroller(window)
        self.store_body.pack(fill='both', expand=True, padx=20, pady=(0, 16))
        self.render_store()
        if not self.catalog and not self.catalog_busy:
            self.download('catalog', module_catalog.catalog)

    def render_store(self):
        if not hasattr(self, 'store_body') or not self.store_body.winfo_exists():
            return
        for child in self.store_body.winfo_children():
            child.destroy()
        if not self.catalog:
            text = self.tr('Каталог ещё не загружен.', 'Catalog has not been loaded.')
            self.label(self.store_body, text, muted=True).pack(anchor='w')
            return
        installed = {name for name in self.config['modules'] if (MODULES_DIR / name / '__init__.py').is_file()}
        for name, metadata in sorted(self.catalog.items()):
            row = ctk.CTkFrame(self.store_body, fg_color=self.surface, border_color=self.line,
                               border_width=1, corner_radius=22)
            row.pack(fill='x', pady=(0, 8), padx=(0, 12))
            row.columnconfigure(0, weight=1)
            self.label(row, metadata.get('title') or name, size=16, bold=True,
                       wraplength=440, justify='left').grid(row=0, column=0, sticky='w', padx=(16, 8), pady=10)
            if name in installed:
                control = self.label(row, self.tr('Скачан', 'Downloaded'), muted=True)
            else:
                control = self.button(row, self.tr('Скачать', 'Download'),
                                      lambda name=name: self.install(name), primary=True)
            control.grid(row=0, column=1, sticky='e', padx=(0, 16), pady=10)
            description = metadata.get('description', '')
            if description:
                self.label(row, description, muted=True, wraplength=475, justify='left').grid(
                    row=1, column=0, columnspan=2, sticky='w', padx=16, pady=(0, 10))

    def install(self, name):
        if name not in self.catalog:
            return
        if messagebox.askyesno('GitHub', self.tr(f'Скачать модуль {name}?', f'Download module {name}?'), parent=self.store_window):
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
        return self.env_original is not None and self.env_text.get('1.0', 'end-1c') != self.env_visible

    def discard(self):
        return messagebox.askyesno('Ada Desktop', self.tr('Сбросить несохранённые изменения?', 'Discard unsaved changes?'), parent=self.root)

    def confirm_discard(self):
        return not (self.env_dirty() or self.config_dirty() or self.pet_dirty()) or self.discard()

    def pet_dirty(self):
        return any(field.get() != original for field, original in self.pet_fields.values())

    def saved(self):
        self.status.set(self.tr('Сохранено. Настройки процесса вступят в силу после перезапуска.',
                                'Saved. Process settings apply after restart.'))

    def error(self, text):
        if self.tray is not None and self.root.state() == 'withdrawn':
            self.status.set(text)
            return
        messagebox.showerror('Ada Desktop', text, parent=self.root)

    def perform(self, function):
        try:
            function()
        except Exception as exc:
            self.error(str(exc))

    def tick(self):
        while not self.results.empty():
            kind, value = self.results.get_nowait()
            if kind == 'tray':
                self.tray_action(value)
                if not self.root.winfo_exists():
                    return
            elif kind == 'state':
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
                    self.render_store()
                elif kind == 'installed':
                    self.perform(self.add_installed)
                    self.render_store()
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
            if key in self.fields:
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
        if self.pet is not None:
            self.perform(self.pet.stop)
        if self.tray is not None:
            self.tray.stop()
        self.busy = True
        self.render_state()
        if not self.worker_thread.is_alive():
            self.root.destroy()
            return
        self.tasks.put('close')
        self.status.set(self.tr('Остановка Ады…', 'Stopping Ada…'))


def main():
    root = ctk.CTk()
    start_hidden = sys.platform == 'win32' and '--tray' in sys.argv[1:]
    if start_hidden:
        root.withdraw()
    try:
        with instance_lock(DATA_DIR / 'launcher.lock'):
            Launcher(root, start_hidden=start_hidden)
            root.mainloop()
    except InstanceRunning:
        if not start_hidden:
            messagebox.showinfo('Ada Desktop', 'Лаунчер уже открыт. / Launcher is already open.', parent=root)
        root.destroy()
    except Exception as exc:
        messagebox.showerror('Ada Desktop', str(exc), parent=root)
        root.destroy()


if __name__ == '__main__':
    if getattr(sys, 'frozen', False) and len(sys.argv) == 3 and sys.argv[1] == '--ada-pet':
        from modules.pet.desktop import run

        run(int(sys.argv[2]))
    elif getattr(sys, 'frozen', False) and sys.argv[1:] == ['--ada-worker']:
        import traceback
        LOGS_DIR.mkdir(parents=True, exist_ok=True)
        with (LOGS_DIR / 'launcher-worker.log').open('a', encoding='utf-8', buffering=1) as error_log:
            sys.stderr = error_log
            try:
                runpy.run_module('main', run_name='__main__')
            except Exception:
                traceback.print_exc()
                raise SystemExit(1) from None
    else:
        main()
