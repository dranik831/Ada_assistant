"""Exercise AIplayer without changing a live Minecraft world."""

import asyncio
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from aiohttp import web
from aiohttp.test_utils import TestServer

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import module_system
from modules import aiplayer
from modules.aiplayer import bridge


async def check_protocol():
    commands = []
    complete_move = asyncio.Event()
    move_completed = asyncio.Event()
    spawned = False

    async def endpoint(request):
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        await ws.send_json({"event": "connected", "protocol": "1.0"})
        async for message in ws:
            command = message.json()
            commands.append(command)
            action = command["type"]
            result = {"event": "task_status", "request_id": command["request_id"], "status": "completed"}
            menu = {"event": "container_open", "container_id": 2, "slots": [{"slot_index": 4, "count": 3}]}
            if action == "get_state":
                if not spawned:
                    continue
                await ws.send_json({"event": "state", "fsm_state": "IDLE"})
                await ws.send_json({"event": "state", "position": dict(x=2, y=60, z=2), "nearby_blocks": []})
            elif action == "move_to":
                await ws.send_json({**result, "request_id": "other"})
                await ws.send_json({**result, "status": "started"})
                await complete_move.wait()
                await ws.send_json(result)
                move_completed.set()
            elif action == "interact_block":
                await ws.send_json(menu)
                await ws.send_json(result)
            elif action == "click_slot":
                await ws.send_json({**menu, "slots": [{"slot_index": 4, "count": 0}]})
            elif action == "cancel_task":
                await ws.send_json({**result, "status": "cancelled"})
            elif action in {"mine_block", "build_line"}:
                await ws.send_json(result)
        return ws

    app = web.Application()
    app.router.add_get("/", endpoint)
    async with TestServer(app) as server:
        allowed = False
        registry = module_system.ModuleRegistry({"tools": SimpleNamespace(is_direct_owner_request=lambda: allowed)})
        registry.modules["aiplayer"] = module_system.ModuleInfo(name="aiplayer", enabled=True)
        with patch.dict("os.environ", {"AIPLAYER_PORT": str(server.port)}), patch.object(bridge, "REPLY_TIMEOUT", 0.15):
            aiplayer.setup(module_system.ModuleContext(registry, "aiplayer"))
            tools = registry.tool_functions()
            try:
                assert "Telegram" in await tools["aiplayer_state"]()
                assert not commands
                allowed = True
                not_spawned = json.loads(await tools["aiplayer_move"](2, 60, 2))
                assert "Команда не отправлена" in not_spawned["message"]
                assert [command["type"] for command in commands] == ["get_state"]
                spawned = True
                assert json.loads(await tools["aiplayer_state"]())["position"]["y"] == 60
                move = json.loads(await tools["aiplayer_move"](2, 60, 2))
                assert move["status"] == "unconfirmed" and move["last_event"]["status"] == "started"
                assert "message" in json.loads(await tools["aiplayer_move"](3, 60, 2))
                assert [cmd["type"] for cmd in commands].count("move_to") == 1
                complete_move.set()
                await asyncio.wait_for(move_completed.wait(), 1)
                assert json.loads(await tools["aiplayer_state"]())["position"]["y"] == 60
                assert json.loads(await tools["aiplayer_task"]())["status"] == "completed"
                assert json.loads(await tools["aiplayer_mine"]("minecraft:oak_log", 2, 8))["status"] == "completed"
                assert commands[-1]["block_id"] == "minecraft:oak_log" and commands[-1]["count"] == 2
                start, end = dict(x=3, y=60, z=2), dict(x=4, y=60, z=2)
                assert json.loads(await tools["aiplayer_build"]("minecraft:oak_planks", start, end))["status"] == "completed"
                assert commands[-1]["from"] == start and commands[-1]["to"] == end
                assert json.loads(await tools["aiplayer_interact"](2, 60, 2))["status"] == "completed"
                assert "message" in json.loads(await tools["aiplayer_click"](3, 4))
                clicked = json.loads(await tools["aiplayer_click"](2, 4))
                assert clicked["slots"][0]["count"] == 0 and "container_id" not in commands[-1]
                assert json.loads(await tools["aiplayer_cancel"]())["status"] == "cancelled"
                assert json.loads(await tools["aiplayer_task"]())["status"] == "cancelled"
            finally:
                complete_move.set()
                await registry.call_all(module_system.HOOK_SHUTDOWN)


if __name__ == "__main__":
    asyncio.run(check_protocol())
    print("AIplayer protocol checks passed")
