"""Portable installation layout and on-disk settings shared by all entry points."""
import json
import io
import os
import shutil
import sys
import tempfile
import time
from contextlib import contextmanager
from copy import deepcopy
from pathlib import Path

from dotenv import dotenv_values
from dotenv.parser import parse_stream

from process_lock import InstanceRunning, instance_lock

BASE_DIR = Path(sys.executable if getattr(sys, 'frozen', False) else __file__).resolve().parent
CONFIG_DIR = BASE_DIR / 'config'
DATA_DIR = BASE_DIR / 'data'
CACHE_DIR = DATA_DIR / 'cache'
LOGS_DIR = DATA_DIR / 'logs'
MODULES_DIR = BASE_DIR / 'modules'
ENV_FILE = CONFIG_DIR / '.env'
PERSONALITY_FILE = CONFIG_DIR / 'personality.json'
PERSONA_LOCAL_FILE = CONFIG_DIR / 'persona_local.txt'
CONFIG_FILE = CONFIG_DIR / 'config.json'
RESOURCES = Path(__file__).resolve().parent / 'config'
CONTROL_BOT = 'control_bot'
MODULE_SETTINGS = {
    'aiplayer': ('AIPLAYER_',),
    'browser_control': ('BROWSER_',),
    CONTROL_BOT: ('CONTROL_BOT_', 'CONTROL_WEB_'),
    'email': ('EMAIL_',),
    'minecraft': ('MINECRAFT_',),
    'pc_control': ('SYSTEM_COMMAND_ALLOWLIST',),
    'pet': ('PET_',),
    'schedule_college': ('UKRTB_',),
    'secretary': ('SECRETARY_ENABLED', 'SCHEDULE_FILE'),
    'voice': ('VOICE_', 'WHISPER_', 'RIME_'),
}
DISABLED_ENV = '# ada-disabled: '
RETIRED_VOICE_SETTINGS = {'VOICE_STT_LANGUAGE', 'VOICE_TTS_LANGUAGE', 'VOICE_TTS_TIME_SCALE'}


def module_names(directory):
    return sorted(p.name for p in directory.iterdir() if p.name != CONTROL_BOT
                  and p.is_dir() and p.name.isidentifier()
                  and not p.name.startswith('_') and (p / '__init__.py').is_file())


def _write(path, text):
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix='.ada-tmp-')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8', newline='') as out:
            out.write(text)
        os.replace(temp, path)
    finally:
        Path(temp).unlink(missing_ok=True)


@contextmanager
def _locked():
    deadline = time.monotonic() + 5
    while True:
        lock = instance_lock(DATA_DIR / 'settings.lock')
        try:
            lock.__enter__()
            break
        except InstanceRunning:
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.05)
    try:
        yield
    finally:
        lock.__exit__(None, None, None)


def _legacy_value(value, default):
    if isinstance(default, list):
        return [s.strip() for s in value.split(',') if s.strip()]
    if isinstance(default, bool):
        if value.strip().lower() in {'1', 'true', 'yes', 'on', 'да'}:
            return True
        if value.strip().lower() in {'0', 'false', 'no', 'off', 'нет', ''}:
            return False
        raise ValueError('Invalid boolean')
    return type(default)(value)


def as_text(value):
    if isinstance(value, list):
        return ','.join(value)
    if isinstance(value, bool):
        return str(value).lower()
    return str(value)


def module_setting_owners(key):
    return [name for name, patterns in MODULE_SETTINGS.items() if any(
        key.startswith(pattern) if pattern.endswith('_') else key == pattern
        for pattern in patterns
    )]


def setting_enabled(key, modules):
    if key.startswith('RIME_'):
        return False
    owners = module_setting_owners(key)
    return not owners or any(modules.get(name, False) for name in owners)


def _env_bindings(text):
    return parse_stream(io.StringIO(text))


def env_editor_text(text):
    return ''.join(line for binding in _env_bindings(text) for line in binding.original.string.splitlines(keepends=True)
                   if binding.key is not None or not line.startswith(DISABLED_ENV))


def _join_env(*parts):
    result = ''
    for part in filter(None, parts):
        if result and not result.endswith('\n'):
            result += '\n'
        result += part
    return result


def _decode_disabled_env(text):
    # Parse before decoding marked comments so a matching line inside a quoted value stays literal.
    return ''.join(
        line.removeprefix(DISABLED_ENV) if binding.key is None and not binding.error else line
        for binding in _env_bindings(text) for line in binding.original.string.splitlines(keepends=True)
    )


def env_values_for_redaction(text):
    return [(binding.key, binding.value) for binding in _env_bindings(_decode_disabled_env(text)) if binding.key]


def _sync_env(text, template, modules):
    bindings = list(_env_bindings(_decode_disabled_env(text)))
    keys = {b.key for b in bindings}
    lines = []
    for binding in bindings:
        original = binding.original.string
        if binding.key and not setting_enabled(binding.key, modules):
            value = original.lstrip('\r\n')
            original = original[:len(original) - len(value)] + ''.join(
                DISABLED_ENV + line for line in value.splitlines(keepends=True)
            )
        lines.append(original)
    additions = [b.original.string.lstrip('\r\n') for b in _env_bindings(template)
                 if b.key and module_setting_owners(b.key) and b.key not in keys and setting_enabled(b.key, modules)]
    return _join_env(''.join(lines), ''.join(additions))


def publish_module(package, target):
    with _locked():
        if target.exists():
            raise FileExistsError(target.name)
        config = json.loads(CONFIG_FILE.read_text('utf-8-sig'))
        config['modules'][target.name] = False
        _write(CONFIG_FILE, json.dumps(config, ensure_ascii=False, indent=2) + '\n')
        package.rename(target)


def save_env(text, original):
    bindings = list(_env_bindings(text))
    if any(binding.error for binding in bindings):
        raise ValueError('Invalid .env syntax')
    with _locked():
        if ENV_FILE.read_text('utf-8') != original:
            raise ValueError('.env changed on disk. Reload before saving.')
        modules = json.loads(CONFIG_FILE.read_text('utf-8-sig'))['modules']
        if any(binding.key and not setting_enabled(binding.key, modules) for binding in bindings):
            raise ValueError('Enable the module before editing its .env settings.')
        hidden = ''.join(line for binding in _env_bindings(original) if binding.key is None
                         for line in binding.original.string.splitlines(keepends=True) if line.startswith(DISABLED_ENV))
        template = (RESOURCES / '.env.example').read_text('utf-8')
        saved = _sync_env(_join_env(env_editor_text(text), hidden), template, modules)
        _write(ENV_FILE, saved)
        return saved


def refresh(changes=None):
    """Read, migrate once, and register new packages without executing them."""
    for folder in (CONFIG_DIR, CACHE_DIR, LOGS_DIR, MODULES_DIR):
        folder.mkdir(parents=True, exist_ok=True)
    with _locked():
        defaults = json.loads((RESOURCES / 'defaults.json').read_text('utf-8'))['settings']
        old = json.loads(CONFIG_FILE.read_text('utf-8-sig')) if CONFIG_FILE.exists() else {}
        original_config = deepcopy(old)
        settings = defaults.copy()
        modules = {}
        names = module_names(MODULES_DIR)
        if (MODULES_DIR / CONTROL_BOT / '__init__.py').is_file():
            names.append(CONTROL_BOT)
        legacy = BASE_DIR / '.env'
        legacy_settings = set()
        migrating = legacy.exists()
        if migrating:
            values = dotenv_values(legacy, encoding='utf-8-sig')
            public = set(defaults) | {'LLM_PROVIDER'}
            legacy_settings = defaults.keys() & values.keys()
            for key in legacy_settings:
                settings[key] = _legacy_value(values[key] or '', defaults[key])
            if values.get('LLM_PROVIDER') and not values.get('LLM_PROVIDERS'):
                first = values['LLM_PROVIDER'].strip().lower()
                settings['LLM_PROVIDERS'] = [first] if first == 'gemini' else [first, 'gemini']
            for name in names:
                for key in (f'MODULE_{name.upper()}', f'{name.upper()}_ENABLED', name.upper()):
                    if key in values and values[key]:
                        modules[name] = _legacy_value(values[key], False)
                        public.add(key)
                        break
            with legacy.open(encoding='utf-8-sig') as source:
                bindings = list(parse_stream(source))
            if any(b.error for b in bindings):
                raise ValueError('Invalid entry in legacy .env; migration stopped')
            private = ''.join(b.original.string for b in bindings if b.key and b.key not in public)
        if changes is None:
            changes = {}
        if not isinstance(changes, dict) or changes.keys() - {'settings', 'modules'}:
            raise ValueError('Expected settings or modules')
        if not all(isinstance(group, dict) for group in changes.values()):
            raise ValueError('Expected JSON objects')
        for group in ('settings', 'disabled_settings'):
            previous = old.get(group, {})
            for key in RETIRED_VOICE_SETTINGS:
                previous.pop(key, None)
            if previous.get('WHISPER_MODE') == 'rime':
                previous['WHISPER_MODE'] = 'local'
            if previous.get('VOICE_TTS_SPEAKER') == 'astra':
                previous['VOICE_TTS_SPEAKER'] = defaults['VOICE_TTS_SPEAKER']
        settings.update(old.get('disabled_settings', {}))
        settings.update(old.get('settings', {}))
        settings.update(changes.get('settings', {}))
        if (old.get('settings', {}).get('PET_PORT') == 0
                and 'PET_PORT' not in changes.get('settings', {})):
            settings['PET_PORT'] = defaults['PET_PORT']
        for key, value in settings.items():
            if key not in defaults or not (type(value) is type(defaults[key]) or
                    (type(defaults[key]) is float and type(value) is int)):
                raise ValueError(f'Invalid config.json setting: {key}')
            if isinstance(value, list) and not all(isinstance(item, str) for item in value):
                raise ValueError(f'Expected strings in {key}')
        modules.update(old.get('modules', {}))
        for name in names:
            modules.setdefault(name, name == CONTROL_BOT)
        if changes.get('modules', {}).keys() - set(names):
            raise ValueError('Unknown module')
        modules.update(changes.get('modules', {}))
        if any(type(flag) is not bool for flag in modules.values()):
            raise ValueError('Module flags must be JSON booleans')
        if not 1 <= settings['CONTROL_WEB_PORT'] <= 65535:
            raise ValueError('Invalid control port')
        if not 0 <= settings['PET_PORT'] <= 65535:
            raise ValueError('Invalid pet port')
        if not 1 <= settings['LLM_MAX_STEPS'] <= 50:
            raise ValueError('LLM_MAX_STEPS must be between 1 and 50')
        if not 1 <= settings['LLM_FALLBACK_MESSAGES'] <= 1000:
            raise ValueError('LLM_FALLBACK_MESSAGES must be between 1 and 1000')
        if not 1 <= settings['LLM_TIMEOUT_SECONDS'] <= 120:
            raise ValueError('LLM_TIMEOUT_SECONDS must be between 1 and 120')
        if settings['LLM_STARTUP_TIMEOUT_SECONDS'] < 1:
            raise ValueError('LLM_STARTUP_TIMEOUT_SECONDS must be positive')
        if not 0.2 <= settings['MESSAGE_DEBOUNCE_SECONDS'] <= 10:
            raise ValueError('MESSAGE_DEBOUNCE_SECONDS must be between 0.2 and 10')
        if set(settings['LLM_PROVIDERS']) - {'openai_compatible', 'gemini', 'anthropic'}:
            raise ValueError('Unknown LLM provider')
        active = {key: value for key, value in settings.items() if setting_enabled(key, modules)}
        result = {'settings': active, 'modules': modules}
        archived = {key: value for key, value in old.get('disabled_settings', {}).items() if key not in active}
        # A first run has no previously entered values to archive.
        for key in (old.get('settings', {}).keys() | changes.get('settings', {}).keys() | legacy_settings) - active.keys():
            archived[key] = settings[key]
        stored = {**result, 'disabled_settings': archived} if archived else result
        template = (RESOURCES / '.env.example').read_text('utf-8')
        current_env = ENV_FILE.read_text('utf-8') if ENV_FILE.exists() else None
        base_env = private if migrating else current_env
        if base_env is None:
            base_env = ''.join(b.original.string for b in _env_bindings(template)
                               if not b.key or setting_enabled(b.key, modules))
        updated_env = _sync_env(base_env, template, modules)
        if migrating and current_env not in (None, private, updated_env):
            raise ValueError('Both .env files exist and differ; reconcile locally before migration')
        if current_env != updated_env:
            _write(ENV_FILE, updated_env)
        if stored != original_config:
            _write(CONFIG_FILE, json.dumps(stored, ensure_ascii=False, indent=2) + '\n')
        if migrating:
            legacy.unlink()
        for source, dest in ((BASE_DIR / 'personality.json', PERSONALITY_FILE),
                             (DATA_DIR / 'persona_local.txt', PERSONA_LOCAL_FILE)):
            if source.exists() and not dest.exists():
                source.rename(dest)
        if not PERSONALITY_FILE.exists():
            shutil.copyfile(RESOURCES / 'personality.default.json', PERSONALITY_FILE)
        return result
