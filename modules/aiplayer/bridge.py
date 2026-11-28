"""Client for the local AIplayer WebSocket 1.0 protocol."""

import asyncio
import json
from uuid import uuid4

import aiohttp

TERMINAL_STATUSES = {"completed", "failed", "cancelled"}
REPLY_TIMEOUT = 5


class Bridge:
    def __init__(self, port):
        self.url = f"ws://127.0.0.1:{port}"
        self.lock = asyncio.Lock()
        self.session = self.socket = self.reader = None
        self.events = asyncio.Queue(maxsize=128)
        self.pending = None
        self.cancel_id = None
        self.status = None
        self.menu = None

    async def close(self):
        if self.reader:
            self.reader.cancel()
            await asyncio.gather(self.reader, return_exceptions=True)
        if self.session:
            await self.session.close()
        self.reader = self.socket = self.session = None

    async def _connect(self):
        if self.reader and not self.reader.done() and not self.socket.closed:
            return
        await self.close()
        self.menu = None
        self.events = asyncio.Queue(maxsize=128)
        self.session = aiohttp.ClientSession()
        try:
            async with asyncio.timeout(5):
                self.socket = await self.session.ws_connect(self.url, heartbeat=20)
                hello = await self.socket.receive_json()
                if not isinstance(hello, dict) or hello.get("event") != "connected" or hello.get("protocol") != "1.0":
                    raise ValueError("Ожидался AIplayer с протоколом 1.0.")
        except BaseException:
            await self.close()
            raise
        self.reader = asyncio.create_task(self._read())

    async def _read(self):
        try:
            async for message in self.socket:
                if message.type != aiohttp.WSMsgType.TEXT:
                    continue
                try:
                    event = json.loads(message.data)
                except ValueError:
                    continue
                if not isinstance(event, dict):
                    continue
                if event.get("event") == "container_open":
                    self.menu = event
                if self.pending and event.get("event") == "task_status" and event.get("request_id") == self.pending:
                    self.status = event
                if (self.cancel_id and event.get("event") == "task_status"
                        and event.get("request_id") == self.cancel_id and event.get("status") == "cancelled"):
                    self.pending, self.cancel_id, self.status = None, None, event
                if self.events.full():
                    self.events.get_nowait()
                self.events.put_nowait(event)
        except (aiohttp.ClientError, OSError):
            pass
        finally:
            if self.events.full():
                self.events.get_nowait()
            self.events.put_nowait(None)

    async def _send(self, action, request_id, payload):
        while not self.events.empty():
            self.events.get_nowait()
        await self.socket.send_json({"type": action, "request_id": request_id, **payload})

    async def _wait(self, matches, timeout):
        async with asyncio.timeout(timeout):
            while True:
                event = await self.events.get()
                if event is None:
                    raise ConnectionError("AIplayer отключился.")
                if matches(event):
                    return event

    def task_running(self):
        return bool(self.pending and (not self.status or self.status.get("status") not in TERMINAL_STATUSES))

    def task_status(self):
        if self.status:
            return self.status
        if self.pending:
            return {"request_id": self.pending, "status": "unconfirmed"}
        return {"message": "Нет отслеживаемой задачи."}

    async def _state(self):
        await self._send("get_state", uuid4().hex, {})
        return await self._wait(lambda event: event.get("event") == "state" and "nearby_blocks" in event, REPLY_TIMEOUT)

    async def request(self, action, payload):
        async with self.lock:
            await self._connect()
            if action == "get_state":
                return await self._state()
            if action != "cancel_task" and self.task_running():
                return {"message": "Предыдущая задача ещё не подтверждена. Проверь aiplayer_task или используй aiplayer_cancel.",
                        "request_id": self.pending}
            try:
                await self._state()
            except TimeoutError:
                return {"message": "Персонаж не ответил на проверку состояния. Команда не отправлена; проверь /aibot status."}
            request_id = uuid4().hex
            if action == "click_slot":
                if not self.menu or self.menu.get("container_id") != payload.pop("container_id"):
                    return {"message": "Открой контейнер через aiplayer_interact заново и проверь его ID."}
                if not any(row.get("slot_index") == payload["slot_index"] for row in self.menu.get("slots", [])):
                    return {"message": "Такого слота нет в последнем снимке меню."}
                menu_id = self.menu["container_id"]
                self.menu = None
                await self._send(action, request_id, payload)
                event = await self._wait(lambda e: e.get("event") == "container_open", REPLY_TIMEOUT)
                if event.get("container_id") != menu_id:
                    return {"message": "Меню сменилось. Клик по исходному контейнеру не подтверждён."}
                return event
            if action == "close_menu":
                self.menu = None
                await self._send(action, request_id, payload)
                return {"message": "Запрос закрытия отправлен. Протокол AIplayer не подтверждает закрытие меню."}
            self.menu = None
            if action != "cancel_task":
                self.cancel_id = None
                self.pending, self.status = request_id, None
            else:
                self.cancel_id = request_id
            await self._send(action, request_id, payload)
            try:
                event = await self._wait(
                    lambda e: e.get("request_id") == request_id and e.get("event") == "task_status"
                    and e.get("status") in TERMINAL_STATUSES, REPLY_TIMEOUT,
                )
            except (TimeoutError, ConnectionError):
                return {"request_id": request_id, "status": "unconfirmed", "last_event": self.status if action != "cancel_task" else None,
                        "message": "Итог ещё не получен. Проверь aiplayer_task; не отправляй действие повторно."}
            return event
