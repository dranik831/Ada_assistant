"""Install external Ada packages from one public GitHub release."""
import hashlib
import json
import re
import shutil
import tempfile
import zipfile
from pathlib import Path, PurePosixPath
from urllib.request import urlopen

from settings_store import MODULES_DIR, publish_module, refresh

RELEASE = 'https://github.com/dranik831/Ada_assistant/releases/download/ada-modules/'
MAX_ARCHIVE = 32 * 1024 * 1024
INTERNAL_PACKAGES = {'control_bot'}


def download(asset, limit):
    if not re.fullmatch(r'[a-zA-Z0-9_-]+\.(zip|json)', asset):
        raise ValueError('Invalid GitHub asset name')
    with urlopen(RELEASE + asset, timeout=15) as response:
        data = response.read(limit + 1)
    if len(data) > limit:
        raise ValueError('GitHub asset exceeds the size limit')
    return data


def catalog():
    rows = json.loads(download('modules.json', 256 * 1024))
    if not isinstance(rows, list):
        raise ValueError('modules.json must contain a list')
    result = {}
    for row in rows:
        if not isinstance(row, dict) or any(not isinstance(row.get(key), str)
                                            for key in ('id', 'asset', 'sha256')):
            raise ValueError('Invalid catalog entry')
        name = row['id']
        if (not re.fullmatch(r'[a-z][a-z0-9_]{0,63}', name) or name in INTERNAL_PACKAGES or name in result
                or not re.fullmatch(r'[a-zA-Z0-9_-]+\.zip', row['asset'])
                or not re.fullmatch(r'[a-f0-9]{64}', row['sha256'])):
            raise ValueError('Invalid or duplicate catalog entry')
        if any(not isinstance(row.get(key, ''), str) or len(row.get(key, '')) > limit
               for key, limit in (('title', 64), ('description', 280))):
            raise ValueError('Invalid module title or description')
        result[name] = row
    return result


def install(name, row):
    if not re.fullmatch(r'[a-z][a-z0-9_]{0,63}', name) or name in INTERNAL_PACKAGES:
        raise ValueError('Invalid package name')
    target = MODULES_DIR / name
    if target.exists():
        raise FileExistsError(name)
    data = download(row['asset'], MAX_ARCHIVE)
    if hashlib.sha256(data).hexdigest() != row['sha256']:
        raise ValueError('ZIP SHA-256 mismatch')
    with tempfile.TemporaryDirectory(prefix='_install_', dir=MODULES_DIR) as temp:
        archive = Path(temp) / 'package.zip'
        archive.write_bytes(data)
        with zipfile.ZipFile(archive) as zipped:
            entries = zipped.infolist()
            if len(entries) > 2000 or sum(item.file_size for item in entries) > 128 * 1024 * 1024:
                raise ValueError('ZIP exceeds the extraction limit')
            for item in entries:
                path = PurePosixPath(item.filename)
                if (not path.parts or path.parts[0] != name or '..' in path.parts
                        or any(not re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_.-]*', part)
                               or part.endswith('.') or PurePosixPath(part).is_reserved()
                               for part in path.parts)
                        or (item.external_attr >> 16) & 0o170000 == 0o120000):
                    raise ValueError('Invalid file path in ZIP')
                if item.is_dir():
                    (Path(temp) / path).mkdir(parents=True, exist_ok=True)
                else:
                    dest = Path(temp) / path
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    with zipped.open(item) as source, dest.open('xb') as out:
                        shutil.copyfileobj(source, out)
        package = Path(temp) / name
        if not (package / '__init__.py').is_file():
            raise ValueError('ZIP must contain <id>/__init__.py')
        refresh()
        # A removed module can still have a saved enabled flag. Publish and reset
        # it under the same lock used by discovery.
        publish_module(package, target)
