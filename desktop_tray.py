"""Windows notification area and per-user startup registration."""
import subprocess
import sys
from pathlib import Path

RUN_KEY = r'Software\Microsoft\Windows\CurrentVersion\Run'
RUN_NAME = 'Ada Desktop'


def startup_command():
    executable = Path(sys.executable)
    args = [str(executable)]
    if not getattr(sys, 'frozen', False):
        pythonw = executable.with_name('pythonw.exe')
        if pythonw.is_file():
            args[0] = str(pythonw)
        args.append(str(Path(__file__).with_name('launcher.py').resolve()))
    return subprocess.list2cmdline([*args, '--tray'])


def startup_enabled():
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            return winreg.QueryValueEx(key, RUN_NAME)[0] == startup_command()
    except FileNotFoundError:
        return False


def set_startup(enabled):
    import winreg

    command = startup_command()
    if enabled and len(command) > 260:
        raise ValueError('Windows startup command exceeds 260 characters.')
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
        if enabled:
            winreg.SetValueEx(key, RUN_NAME, 0, winreg.REG_SZ, command)
        else:
            try:
                winreg.DeleteValue(key, RUN_NAME)
            except FileNotFoundError:
                pass


def create_tray(post, translate):
    import pystray
    from PIL import Image, ImageDraw

    image = Image.new('RGBA', (64, 64))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((1, 1, 62, 62), radius=13, fill='#b9ace9')
    draw.polygon([(13, 49), (27, 14), (37, 14), (51, 49), (42, 49), (39, 41),
                  (25, 41), (22, 49)], fill='#1b1b22')
    draw.polygon([(28, 34), (32, 23), (36, 34)], fill='#b9ace9')

    def item(action, ru, en, **options):
        return pystray.MenuItem(lambda _: translate(ru, en), lambda *_: post(action), **options)

    menu = pystray.Menu(
        item('show', 'Открыть Аду', 'Open Ada', default=True),
        pystray.Menu.SEPARATOR,
        item('start', 'Запустить Аду', 'Start Ada'),
        item('stop', 'Остановить Аду', 'Stop Ada'),
        item('restart', 'Перезапустить Аду', 'Restart Ada'),
        pystray.Menu.SEPARATOR,
        item('exit', 'Выйти', 'Exit'),
    )
    return pystray.Icon('AdaDesktop', image, 'Ada Desktop', menu)
