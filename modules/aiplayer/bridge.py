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
        self.status_changed = asyncio.Event()
        self.menu = None
        self.chat = asyncio.Queue(maxsize=8)
        self.telemetry = None
        self.features = []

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
        self.telemetry = None
        while not self.chat.empty():
            self.chat.get_nowait()
        self.events = asyncio.Queue(maxsize=128)
        self.session = aiohttp.ClientSession()
        try:
            async with asyncio.timeout(5):
                self.socket = await self.session.ws_connect(self.url, heartbeat=20)
                hello = await self.socket.receive_json()
                if not isinstance(hello, dict) or hello.get("event") != "connected" or hello.get("protocol") != "1.0":
                    raise ValueError("Ожидался AIplayer с протоколом 1.0.")
                self.features = hello.get("features", [])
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
                if event.get("event") == "player_chat":
                    if self.chat.full():
                        self.chat.get_nowait()
                    self.chat.put_nowait(event)
                    continue
                if event.get("event") == "state":
                    self.telemetry = (asyncio.get_running_loop().time(), event)
                if event.get("event") == "container_open":
                    self.menu = event
                if self.pending and event.get("event") == "task_status" and event.get("request_id") == self.pending:
                    self.status = event
                    self.status_changed.set()
                if (self.cancel_id and event.get("event") == "task_status"
                        and event.get("request_id") == self.cancel_id and event.get("status") == "cancelled"):
                    self.pending, self.cancel_id, self.status = None, None, event
                    self.status_changed.set()
                if self.events.full():
                    self.events.get_nowait()
                self.events.put_nowait(event)
        except (aiohttp.ClientError, OSError):
            pass
        finally:
            self.status_changed.set()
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

    async def wait_for_task(self, request_id):
        async with asyncio.timeout(60):
            while self.pending == request_id and self.reader and not self.reader.done():
                if self.status and self.status.get("status") in TERMINAL_STATUSES:
                    return self.status
                self.status_changed.clear()
                await self.status_changed.wait()
        return {"status": "unconfirmed", "message": "Связь с задачей потеряна. Итог не подтверждён."}

    async def _state(self):
        await self._send("get_state", uuid4().hex, {})
        return await self._wait(lambda event: event.get("event") == "state" and "nearby_blocks" in event, REPLY_TIMEOUT)

    def recent_state(self):
        if (self.telemetry and self.reader and not self.reader.done()
                and asyncio.get_running_loop().time() - self.telemetry[0] < 2):
            return self.telemetry[1]
        return None

    async def reply(self, player_uuid, text):
        async with self.lock:
            if self.reader and not self.reader.done():
                await self.socket.send_json({"type": "reply_player", "player_uuid": player_uuid, "text": text[:400]})

    async def connect(self):
        async with self.lock:
            await self._connect()

    async def request(self, action, payload):
        async with self.lock:
            await self._connect()
            if action in {"break_at", "place_at"} and "exact_blocks" not in self.features:
                return {"status": "failed", "message": "Точечные операции требуют AIplayer 0.5.0."}
            if action == "mine_below" and "mine_below" not in self.features:
                return {"message": "Копание под собой требует AIplayer 0.3.0."}
            feature = {"put_away_hand": "inventory_hand", "drop_item": "drop_item"}.get(action)
            if feature and feature not in self.features:
                return {"status": "failed", "message": "Эта операция требует AIplayer 0.4.0."}
            if action == "inventory_state":
                if "inventory" not in self.features:
                    return await self._state()
                request_id = uuid4().hex
                await self._send("get_inventory", request_id, {})
                return await self._wait(lambda e: e.get("event") == "inventory_state" and e.get("request_id") == request_id,
                                        REPLY_TIMEOUT)
            if action == "get_state":
                return await self._state()
            replacing_follow = (action == "follow_player" and self.status
                                and self.status.get("task_type") == "follow_player")
            if action != "cancel_task" and not replacing_follow and self.task_running():
                return {"message": "Предыдущая задача ещё не подтверждена. Проверь aiplayer_task или используй aiplayer_cancel.",
                        "request_id": self.pending}
            try:
                if self.recent_state() is None:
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
                    and (e.get("status") in TERMINAL_STATUSES
                         or action == "follow_player" and e.get("status") == "started"), REPLY_TIMEOUT,
                )
            except (TimeoutError, ConnectionError):
                return {"request_id": request_id, "status": "unconfirmed", "last_event": self.status if action != "cancel_task" else None,
                        "message": "Итог ещё не получен. Проверь aiplayer_task; не отправляй действие повторно."}
            return event
