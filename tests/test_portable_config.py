"""Portable startup, legacy migration and disabled plugin discovery."""
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_portable_config():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        for name in ('config.py', 'settings_store.py', 'module_system.py', 'process_lock.py'):
            shutil.copy(ROOT / name, root)
        (root / 'config').mkdir()
        for name in ('defaults.json', '.env.example', 'personality.default.json'):
            shutil.copy(ROOT / 'config' / name, root / 'config')
        pkg = root / 'modules' / 'demo'
        pkg.mkdir(parents=True)
        (pkg / '__init__.py').write_text('from .helpers import setup\n')
        (pkg / 'helpers.py').write_text('def setup(ctx): ctx.register_capability("demo")\n')
        (root / '.env').write_text('LLM_API_KEY=test-secret\nLLM_PROVIDERS=gemini,anthropic\n')
        code = '''
import sys
sys.path.insert(0, sys.argv[1])
from settings_store import refresh, CONFIG_FILE, ENV_FILE
import module_system as m
assert refresh()['modules'] == {'demo': False}
assert not m.load_modules().active_names() and 'modules.demo' not in sys.modules
assert 'test-secret' not in CONFIG_FILE.read_text() and 'LLM_PROVIDERS' not in ENV_FILE.read_text()
assert refresh()['settings']['LLM_PROVIDERS'] == ['gemini', 'anthropic']
refresh({'modules': {'demo': True}})
assert m.load_modules().capabilities() == ['demo']
before = CONFIG_FILE.read_bytes()
try: refresh({'modules': {'demo': 'false'}})
except ValueError: pass
else: raise AssertionError('Invalid update accepted')
assert CONFIG_FILE.read_bytes() == before
'''
        subprocess.run([sys.executable, '-c', code, tmp], cwd=root.parent, check=True)
        assert not (root / '.env').exists()
        assert json.loads((root / 'config/config.json').read_text('utf-8'))['modules']['demo']


if __name__ == '__main__':
    test_portable_config()
    print('Portable configuration checks passed')
