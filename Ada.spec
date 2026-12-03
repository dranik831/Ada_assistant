from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files

root = Path(SPECPATH)
plugins = sorted(
    '.'.join(path.relative_to(root).with_suffix('').parts).removesuffix('.__init__')
    for path in (root / 'modules').glob('*/*.py')
    if (path.parent / '__init__.py').is_file() and not path.parent.name.startswith('_')
)

a = Analysis(
    ['launcher.py'],
    datas=[(str(root / 'config' / name), 'config')
           for name in ('defaults.json', '.env.example', 'personality.default.json')]
           + [(str(root / 'control_ui'), 'control_ui')]
           + collect_data_files('customtkinter') + collect_data_files('whisper'),
    hiddenimports=['main', *plugins],
)
# Analyze the stock plugins for dependencies, then load their code from modules/.
a.pure = [entry for entry in a.pure if not entry[0].startswith('modules.')]
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, a.binaries, a.datas, [], name='Ada', console=False, upx=False)
