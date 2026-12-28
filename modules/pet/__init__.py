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
                      data=json.dumps(payload, ensure_ascii=False).encode(),
                      headers={'Authorization': f"Bearer {endpoint['token']}",
                               'Content-Type': 'application/json'})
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

    async def show(text=None, animation=None, duration_ms=None):
        if ctx.tools is None or not ctx.tools.is_live_owner_request():
            return 'Пет доступен владельцу в личном чате или локальном меню.'
        payload = {key: value for key, value in {'text': text, 'animation': animation}.items() if value is not None}
        if not payload:
            return 'Укажи текст или анимацию.'
        if text is not None and (not isinstance(text, str) or len(text) > 400):
            return 'Текст должен содержать не больше 400 символов.'
        if animation is not None and animation not in ANIMATIONS:
            return 'Выбери idle, work, watch или click.'
        if duration_ms is not None:
            if type(duration_ms) is not int or not 0 <= duration_ms <= 60000:
                return 'Длительность должна быть целым числом от 0 до 60000 мс.'
            payload['duration_ms'] = duration_ms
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
                          'duration_ms': {'type': 'integer', 'minimum': 0, 'maximum': 60000},
                      })
    ctx.register_capability('pet_show: показать текст или анимацию в окне Пета.')
