"""Smoke test the desktop lifecycle without using a real Telegram session."""
import hashlib
import io
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_launcher():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        for name in ('launcher.py', 'desktop_supervisor.py', 'desktop_tray.py', 'module_catalog.py',
                     'control_web.py', 'control_channel.py', 'process_lock.py', 'settings_store.py'):
            shutil.copy(ROOT / name, root)
        (root / 'modules' / 'control_bot').mkdir(parents=True)
        shutil.copy(ROOT / 'modules' / '__init__.py', root / 'modules')
        shutil.copy(ROOT / 'modules' / 'control_bot' / '__init__.py', root / 'modules' / 'control_bot')
        (root / 'config').mkdir()
        for name in ('defaults.json', '.env.example', 'personality.default.json'):
            shutil.copy(ROOT / 'config' / name, root / 'config')
        (root / 'main.py').write_text('''
import asyncio, os
from pathlib import Path
from control_channel import serve

async def main():
    marker = Path('fail-once')
    if marker.exists():
        marker.unlink()
        raise SystemExit(7)
    stop, ready = asyncio.Event(), asyncio.Event()
    async with serve(Path(os.environ['ADA_CONTROL_ENDPOINT']), os.environ['ADA_CONTROL_SECRET'], None, stop, ready):
        ready.set()
        await stop.wait()

asyncio.run(main())
''', encoding='utf-8')
        package = io.BytesIO()
        with zipfile.ZipFile(package, 'w') as archive:
            archive.writestr('demo/__init__.py', 'raise AssertionError("Installer must not import the module")')
        shutil.copy(__file__, root / 'smoke.py')
        subprocess.run([sys.executable, str(root / 'smoke.py'), package.getvalue().hex(),
                        hashlib.sha256(package.getvalue()).hexdigest()], cwd=root.parent, check=True, timeout=40)


def exercise_ui(package, digest):
    import time
    import customtkinter as ctk
    import module_catalog
    from launcher import Launcher
    import desktop_tray
    from settings_store import BASE_DIR, ENV_FILE, refresh

    import json
    from unittest.mock import patch

    catalog_data = json.dumps([{
        'id': 'demo', 'title': 'Demo', 'description': 'Isolated test package',
        'asset': 'demo.zip', 'sha256': digest,
    }]).encode()
    downloads = []

    def download(asset, limit):
        downloads.append(asset)
        return catalog_data if asset == 'modules.json' else package

    module_catalog.download = download
    root = ctk.CTk()
    root.withdraw()
    desktop_tray.startup_enabled = lambda: False
    refresh()
    Launcher.save_preferences('dark', 'ru', True)
    app = Launcher(root, start_hidden=True)
    assert 'control_bot' not in app.config['modules']
    root.update()
    assert root.state() == 'withdrawn'
    app.tray_action('show')
    root.update()
    assert root.state() == 'normal'
    app.hide_window()
    assert root.state() == 'withdrawn'
    app.toggle_env()
    app.env_text.insert('end', '\nLLM_API_KEY=demo\n')
    app.save_env()
    assert 'LLM_API_KEY=demo' in ENV_FILE.read_text('utf-8')
    app.toggle_env()
    try:
        module_catalog.install('demo', {'asset': 'demo.zip', 'sha256': '0' * 64})
    except ValueError:
        pass
    else:
        raise AssertionError('Invalid digest accepted')
    downloads.clear()
    app.open_module_store()
    deadline = time.monotonic() + 5
    while not app.catalog and time.monotonic() < deadline:
        root.update()
        time.sleep(0.02)
    assert downloads == ['modules.json'], downloads
    deadline = time.monotonic() + 5
    download_button = None
    while download_button is None and time.monotonic() < deadline:
        root.update()
        download_button = next((child for card in app.store_body.winfo_children()
                                for child in card.winfo_children()
                                if isinstance(child, ctk.CTkButton)
                                and child.cget('text') in {'Скачать', 'Download'}), None)
        time.sleep(0.02)
    assert download_button is not None
    with patch('launcher.messagebox.askyesno', return_value=True):
        download_button.invoke()
    deadline = time.monotonic() + 5
    while 'demo.zip' not in downloads and time.monotonic() < deadline:
        root.update()
        time.sleep(0.02)
    assert downloads == ['modules.json', 'demo.zip'], downloads
    while not (BASE_DIR / 'modules' / 'demo' / '__init__.py').is_file() and time.monotonic() < deadline:
        root.update()
        time.sleep(0.02)
    while app.catalog_busy and time.monotonic() < deadline:
        root.update()
        time.sleep(0.02)
    app.add_installed()
    app.render_store()
    assert not app.card_flags['demo'].get()
    assert all(not (isinstance(child, ctk.CTkButton) and child.cget('text') in {'Скачать', 'Download'})
               for card in app.store_body.winfo_children() for child in card.winfo_children())
    card = app.module_body.winfo_children()[0]
    switch = next(child for child in card.winfo_children() if isinstance(child, ctk.CTkSwitch))
    switch.toggle()
    assert app.config_flags['demo'].get() and app.card_flags['demo'].get() and refresh()['modules']['demo']
    app.theme, app.language = 'light', 'en'
    app.build(4)
    assert app.tabs.get() == 'Modules'
    assert ctk.get_appearance_mode() == 'Light'

    for index in range(30):
        package_dir = BASE_DIR / 'modules' / f'scroll_{index}'
        package_dir.mkdir()
        (package_dir / '__init__.py').write_text('', encoding='utf-8')
    app.config = refresh()
    app.module_cards()
    root.deiconify()
    root.update()
    canvas = app.module_body.master
    scrollbar = next(child for child in canvas.master.winfo_children() if isinstance(child, ctk.CTkScrollbar))
    card = app.module_body.winfo_children()[0]
    switch = next(child for child in card.winfo_children() if isinstance(child, ctk.CTkSwitch))
    label = next(child for child in card.winfo_children() if isinstance(child, ctk.CTkLabel))
    for target in (label.winfo_children()[-1], card.winfo_children()[0],
                   switch.winfo_children()[0], scrollbar.winfo_children()[0]):
        canvas.yview_moveto(0)
        root.update_idletasks()
        before = canvas.canvasy(0)
        target.event_generate('<MouseWheel>', delta=-120)
        assert canvas.canvasy(0) - before == 48, str(target)
        target.event_generate('<MouseWheel>', delta=120)
        assert canvas.canvasy(0) == before, str(target)
    root.withdraw()

    def wait_for(state):
        deadline = time.monotonic() + 10
        while (app.state != state or app.busy) and time.monotonic() < deadline:
            root.update()
            time.sleep(0.05)
        assert app.state == state and not app.busy, (app.state, app.busy)

    wait_for('ready')
    app.results.put(('tray', 'restart'))
    deadline = time.monotonic() + 3
    while not app.busy and time.monotonic() < deadline:
        root.update()
        time.sleep(0.02)
    assert app.busy
    wait_for('ready')
    app.tray_action('stop')
    wait_for('stopped')
    (BASE_DIR / 'fail-once').touch()
    app.tray_action('start')
    wait_for('retry')
    assert app.exit_code == 7
    wait_for('ready')
    app.close()
    app.worker_thread.join(timeout=3)
    assert not app.worker_thread.is_alive()


if __name__ == '__main__':
    if len(sys.argv) == 3:
        exercise_ui(bytes.fromhex(sys.argv[1]), sys.argv[2])
    else:
        test_launcher()
        print('Desktop launcher checks passed')
