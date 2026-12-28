"""Desktop pet lifecycle and Ada's output tool."""
import asyncio
import json
import os
import subprocess
import sys
from urllib.request import ProxyHandler, Request, build_opener
from uuid import uuid4

from settings_store import BASE_DIR, DATA_DIR, LOGS_DIR

DESCRIPTION = 'Пет Ады на рабочем столе: анимации и текст'
VERSION = '1.0'
ENDPOINT = DATA_DIR / 'pet-endpoint.json'
ANIMATIONS = ('idle', 'work', 'watch', 'click')
DURATION_FIELDS = ('duration_ms', 'animation_duration_ms', 'text_duration_ms')


def validate(payload):
    if not isinstance(payload, dict) or payload.keys() - {'animation', 'text', *DURATION_FIELDS}:
        raise ValueError('Ожидается JSON с текстом или анимацией.')
    if not payload.keys() & {'text', 'animation'}:
        raise ValueError('Укажи текст или анимацию.')
    if 'animation' in payload and payload['animation'] not in ANIMATIONS:
        raise ValueError('Выбери idle, work, watch или click.')
    if 'text' in payload and (not isinstance(payload['text'], str) or len(payload['text']) > 400):
        raise ValueError('Текст должен содержать не больше 400 символов.')
    for key in DURATION_FIELDS:
        if key in payload and (type(payload[key]) is not int or not 0 <= payload[key] <= 60000):
            raise ValueError(f'{key}: ожидается целое число от 0 до 60000 мс.')
    for key in ('animation', 'text'):
        if f'{key}_duration_ms' in payload and key not in payload:
            raise ValueError(f'Вместе с {key}_duration_ms укажи {key}.')
    return payload


class PetProcess:
    def __init__(self):
        self.child = None

    def start(self):
        if self.child is not None and self.child.poll() is None:
            return
        if sys.platform != 'win32':
            return
        args = [sys.executable]
        args += ['--ada-pet'] if getattr(sys, 'frozen', False) else ['-m', 'modules.pet']
        self.launch_id = uuid4().hex
        with (LOGS_DIR / 'pet.log').open('ab') as log:
            self.child = subprocess.Popen([*args, str(os.getpid()), self.launch_id], cwd=BASE_DIR,
                                          stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                                          creationflags=subprocess.CREATE_NO_WINDOW)

    def stop(self):
        if self.child is not None and self.child.poll() is None:
            try:
                send({}, self.launch_id, '/shutdown')
                self.child.wait(timeout=2)
            except (OSError, ValueError, KeyError, subprocess.TimeoutExpired):
                self.child.terminate()
                self.child.wait(timeout=2)
        self.child = None


def send(payload, launch_id=None, path='/pet'):
    endpoint = json.loads(ENDPOINT.read_text('utf-8'))
    if launch_id is not None and endpoint['launch_id'] != launch_id:
        raise ValueError('This process does not own the endpoint.')
    request = Request(f"http://127.0.0.1:{int(endpoint['port'])}{path}",
                      data=json.dumps(payload, ensure_ascii=False).encode('utf-8'),
                      headers={'Authorization': f"Bearer {endpoint['token']}",
                               'Content-Type': 'application/json; charset=utf-8'})
    with build_opener(ProxyHandler({})).open(request, timeout=1) as response:
        return json.load(response)


def setup(ctx):
    from module_system import HOOK_SHUTDOWN, HOOK_STARTUP

    process = PetProcess()

    def start():
        if os.getenv('ADA_DESKTOP_WORKER') != '1':
            process.start()

    async def stop():
        await asyncio.to_thread(process.stop)

    async def show(text=None, animation=None, duration_ms=None, animation_duration_ms=None, text_duration_ms=None):
        if ctx.tools is None or not ctx.tools.is_live_owner_request():
            return 'Пет доступен владельцу в личном чате или локальном меню.'
        fields = {'text': text, 'animation': animation, 'duration_ms': duration_ms,
                  'animation_duration_ms': animation_duration_ms, 'text_duration_ms': text_duration_ms}
        try:
            payload = validate({key: value for key, value in fields.items() if value is not None})
        except ValueError as exc:
            return str(exc)
        try:
            await asyncio.to_thread(send, payload)
        except (OSError, ValueError, KeyError):
            return 'Пет недоступен. Проверь, запущено ли его окно.'
        return 'Команда передана Пету.'

    ctx.register_hook(HOOK_STARTUP, start)
    ctx.register_hook(HOOK_SHUTDOWN, stop)
    ctx.register_tool('pet_show', show, 'Показать текст или анимацию в настольном окне Пета. '
                      'Используй только по просьбе владельца.', {
                          'text': {'type': 'string', 'maxLength': 400},
                          'animation': {'type': 'string', 'enum': list(ANIMATIONS)},
                          'animation_duration_ms': {'type': 'integer', 'minimum': 0, 'maximum': 60000},
                          'text_duration_ms': {'type': 'integer', 'minimum': 0, 'maximum': 60000},
                      })
    ctx.register_capability('pet_show: показать текст или анимацию в окне Пета.')
