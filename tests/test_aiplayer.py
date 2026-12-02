"""Exercise AIplayer without changing a live Minecraft world."""

import asyncio
import json
import sys
from contextvars import ContextVar
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from aiohttp import web
from aiohttp.test_utils import TestServer

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import module_system
from llm import NormalizedMessage, UniversalAgent
from modules import aiplayer
from modules.aiplayer import bridge
from modules.aiplayer.chat import GameChat
from modules.aiplayer.local import LocalModel


async def check_llm_fallback_priority():
    class Provider:
        def __init__(self, name, fail=False):
            self.name = name
            self.fail = fail
            self.calls = 0

        def __repr__(self):
            return self.name

        async def complete(self, **_kwargs):
            self.calls += 1
            if self.fail:
                raise TimeoutError(self.name)
            return NormalizedMessage(self.name, [])

    agent = UniversalAgent.__new__(UniversalAgent)
    agent.providers = [Provider('primary', fail=True), Provider('fallback')]
    agent._provider_lock = asyncio.Lock()
    agent._preferred_provider = 0
    agent._preferred_remaining = 0
    agent._turn_provider = ContextVar(f'test-llm-turn-{id(agent)}', default=None)
    first_turn = True

    async def run_one_completion(*_args, **_kwargs):
        nonlocal first_turn
        calls_this_turn = 2 if first_turn else 1
        first_turn = False
        result = None
        for _ in range(calls_this_turn):
            result = await agent._completion(messages=[])
        return result
    agent._run_turn = run_one_completion
    with patch('llm.config.LLM_TIMEOUT_SECONDS', 2), patch('llm.config.LLM_STARTUP_TIMEOUT_SECONDS', 2), \
            patch('llm.config.LLM_FALLBACK_MESSAGES', 3):
        first = await agent.run_turn('', '')
        assert first.content == 'fallback'
        assert agent._preferred_remaining == 3
        for expected_remaining in (2, 1, 0):
            assert (await agent.run_turn('', '')).content == 'fallback'
            assert agent._preferred_remaining == expected_remaining
        assert (await agent.run_turn('', '')).content == 'fallback'
        assert agent.providers[0].calls == 2
        assert agent.providers[1].calls == 6


async def check_startup_fallback_holds_for_configured_messages():
    class Provider:
        def __init__(self, name, calls):
            self.name = name
            self.calls = calls
            self.fail = name == 'primary'

        def __repr__(self):
            return self.name

        async def complete(self, **kwargs):
            self.calls.append(self.name)
            if self.fail:
                raise TimeoutError(self.name)
            return NormalizedMessage(self.name, [])

    calls = []
    agent = UniversalAgent.__new__(UniversalAgent)
    agent.providers = [Provider('primary', calls), Provider('fallback', calls)]
    agent._provider_lock = asyncio.Lock()
    agent._preferred_provider = 0
    agent._preferred_remaining = 0
    agent._turn_provider = ContextVar(f'test-llm-turn-{id(agent)}', default=None)
    async def run_one_completion(*_args, **_kwargs):
        return await agent._completion(messages=[])
    agent._run_turn = run_one_completion
    with patch('llm.config.LLM_TIMEOUT_SECONDS', 2), patch('llm.config.LLM_STARTUP_TIMEOUT_SECONDS', 2), \
            patch('llm.config.LLM_FALLBACK_MESSAGES', 3):
        assert await agent.verify_connection()
        assert calls == ['primary', 'fallback']
        for _ in range(3):
            assert (await agent.run_turn('', '')).content == 'fallback'
        assert calls == ['primary', 'fallback', 'fallback', 'fallback', 'fallback']
        agent.providers[0].fail = False
        assert (await agent.run_turn('', '')).content == 'primary'
        assert calls[-1] == 'primary'
        assert agent._preferred_provider == 0 and agent._preferred_remaining == 0


async def check_groq_request():
    model = LocalModel("openai/gpt-oss-120b", base_url="https://api.groq.com/openai/v1/", api_key="test-key")
    with patch("modules.aiplayer.local.aiohttp.ClientSession") as client:
        session = MagicMock()
        client.return_value.__aenter__ = AsyncMock(return_value=session)
        response_context = MagicMock()
        response = MagicMock(status=200)
        response_context.__aenter__ = AsyncMock(return_value=response)
        session.post = MagicMock(return_value=response_context)
        response.json = AsyncMock(return_value={"choices": [{"message": {"content": '{"intent":"ignore","reply":""}'}}]})
        assert (await model.chat_decision("hello", [], False, ""))["intent"] == "ignore"
        call = session.post.call_args
    assert call.args == ("https://api.groq.com/openai/v1/chat/completions",)
    assert call.kwargs["headers"] == {"Authorization": "Bearer test-key"}
    assert call.kwargs["allow_redirects"] is False
    payload = call.kwargs["json"]
    assert payload["reasoning_effort"] == "low" and payload["include_reasoning"] is False
    assert payload["response_format"]["json_schema"]["strict"] is True
    assert set(payload["response_format"]["json_schema"]["schema"]["required"]) == {"intent", "reply"}


async def check_game_chat():
    player = "12345678-1234-4234-8234-123456789abc"
    game_bridge = SimpleNamespace(request=AsyncMock(side_effect=[{"status": "started"}, {"status": "cancelled"}]),
                                  reply=AsyncMock(), features=["public_chat"])
    local = SimpleNamespace(chat_decision=AsyncMock(side_effect=[
        {"intent": "follow"}, {"intent": "stop"}, {"intent": "ignore"},
        {"intent": "reply", "reply": "Привет!"}, {"intent": "follow"},
    ]))
    chat = GameChat(None, game_bridge, local, ContextVar("test_game"), {}, None)
    await chat.handle({"text": "Иди за мной!", "player_uuid": player, "can_control": True})
    game_bridge.request.assert_awaited_once_with("follow_player", {"player_uuid": player})
    game_bridge.reply.assert_awaited_once_with(player, "Иду за тобой.")
    await chat.handle({"text": "Стой", "player_uuid": player, "can_control": True})
    game_bridge.request.assert_awaited_with("cancel_task", {})
    await chat.handle({"text": "Кто-нибудь видел мой дом?", "player_uuid": player})
    game_bridge.reply.assert_awaited_with(player, "Остановилась.")
    guest = "12345678-1234-4234-8234-123456789abd"
    await chat.handle({"text": "Ада, привет", "player_uuid": guest})
    game_bridge.reply.assert_awaited_with(guest, "Привет!")
    assert local.chat_decision.await_args.args[1] == []
    await chat.handle({"text": "Иди за мной", "player_uuid": guest})
    game_bridge.reply.assert_awaited_with(guest, "Управлять моим персонажем может оператор.")
    assert game_bridge.request.await_count == 2


async def check_plan_waits_for_result():
    args = {"x": 2, "y": 60, "z": 2}
    planner = AsyncMock(side_effect=[
        SimpleNamespace(content=json.dumps({"action": "move", "args": args})),
        SimpleNamespace(content=json.dumps({"action": "done", "reply": "Arrived"})),
    ])
    game_bridge = SimpleNamespace(wait_for_task=AsyncMock(return_value={"status": "completed"}))
    local = SimpleNamespace(execute_step=AsyncMock(return_value={"status": "unconfirmed", "request_id": "move-1"}))
    state = AsyncMock(side_effect=['{"position":{"x":0}}', '{"position":{"x":2}}'])
    ctx = SimpleNamespace(service=lambda name: SimpleNamespace(agent=SimpleNamespace(_completion=planner)))
    game_request = ContextVar("test_plan", default=False)
    chat = GameChat(ctx, game_bridge, local, game_request, {"move": AsyncMock()}, state)
    assert "подтвердил шаги (1)" in await chat.plan("Move to x=2", use_main=True)
    game_bridge.wait_for_task.assert_awaited_once_with("move-1")
    assert local.execute_step.await_count == 1 and state.await_count == 2
    payload = json.loads(planner.await_args.kwargs["messages"][-1]["content"])
    assert payload["state"]["position"]["x"] == 2
    assert payload["completed_steps"][0]["args"] == args
    assert not game_request.get()


async def check_fast_steps():
    point = {"x": 2, "y": 60, "z": 2}
    actions = {
        "move": AsyncMock(return_value='{"status":"completed","message":"Arrived"}'),
        "break_at": AsyncMock(return_value='{"status":"failed","message":"Protected"}'),
    }
    local = LocalModel("test")
    local.choose_step = AsyncMock(side_effect=[
        {"action": "done", "reply": "I did it"},
        {"action": "move", "args": point},
        {"action": "ask_main"},
    ])
    planner = AsyncMock(return_value=SimpleNamespace(content=json.dumps({"action": "break_at", "args": point})))
    ctx = SimpleNamespace(service=lambda name: SimpleNamespace(agent=SimpleNamespace(_completion=planner)))
    chat = GameChat(ctx, None, local, ContextVar("fast_steps"), actions, AsyncMock(return_value="{}"))
    assert "ни одного" in await chat.plan("Move and break")
    actions["move"].assert_not_awaited()
    result = await chat.plan("Move and break")
    assert "Подтверждено шагов: 1" in result and "Protected" in result
    actions["move"].assert_awaited_once_with(**point)
    actions["break_at"].assert_awaited_once_with(**point)
    planner.assert_awaited_once()

    actions["break_at"].return_value = '{"status":"completed","message":"Broke block"}'
    actions["place_at"] = AsyncMock(return_value='{"status":"completed","message":"Placed dirt"}')
    local.choose_step = AsyncMock(side_effect=[
        {"action": "move", "args": point},
        {"action": "break_at", "args": point},
        {"action": "place_at", "args": {**point, "block_id": "dirt"}},
        {"action": "done", "reply": "Ignored model claim"},
    ])
    result = await chat.plan("Move, break and place")
    assert "(3): Arrived; Broke block; Placed dirt" in result
    actions["place_at"].assert_awaited_once_with(**point, block_id="dirt")


async def check_protocol():
    commands = []
    complete_move = asyncio.Event()
    move_completed = asyncio.Event()
    spawned = False

    async def endpoint(request):
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        await ws.send_json({"event": "connected", "protocol": "1.0", "features": ["mine_below", "inventory_hand", "drop_item", "exact_blocks"]})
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
            elif action in {"mine_block", "mine_below", "build_line", "break_at", "place_at"}:
                await ws.send_json(result)
            elif action == "put_away_hand":
                await ws.send_json(result)
            elif action == "drop_item":
                await ws.send_json({**result, "status": "completed" if command["count"] <= 3 else "failed"})
        return ws

    app = web.Application()
    app.router.add_get("/", endpoint)
    async with TestServer(app) as server:
        allowed = False
        registry = module_system.ModuleRegistry({"tools": SimpleNamespace(aiplayer_allowed=lambda: allowed)})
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
                assert json.loads(await tools["aiplayer_mine"]("minecraft:dirt", 2, 8, bare_hand=True))["status"] == "completed"
                assert commands[-1]["block_id"] == "minecraft:dirt" and commands[-1]["count"] == 2
                assert commands[-1]["bare_hand"] is True
                assert json.loads(await tools["aiplayer_dig_below"]())["status"] == "completed"
                assert commands[-1]["type"] == "mine_below" and commands[-1]["count"] == 2 and commands[-1]["bare_hand"] is True
                assert json.loads(await tools["aiplayer_break_at"](2, 59, 3))["status"] == "completed"
                assert (commands[-1]["type"], commands[-1]["x"], commands[-1]["y"], commands[-1]["z"]) == ("break_at", 2, 59, 3)
                assert json.loads(await tools["aiplayer_place_at"](2, 59, 3, "dirt"))["status"] == "completed"
                assert (commands[-1]["type"], commands[-1]["block_id"]) == ("place_at", "minecraft:dirt")
                assert json.loads(await tools["aiplayer_put_away"]())["status"] == "completed"
                assert commands[-1]["type"] == "put_away_hand" and commands[-1]["hand"] == "MAIN_HAND"
                assert json.loads(await tools["aiplayer_put_away"]("OFF_HAND"))["status"] == "completed"
                assert commands[-1]["hand"] == "OFF_HAND"
                assert json.loads(await tools["aiplayer_drop"](4, "dirt", 2))["status"] == "completed"
                assert commands[-1]["type"] == "drop_item"
                assert (commands[-1]["slot"], commands[-1]["item_id"], commands[-1]["count"]) == (4, "minecraft:dirt", 2)
                assert json.loads(await tools["aiplayer_drop"](4, "dirt", 4))["status"] == "failed"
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
    asyncio.run(check_llm_fallback_priority())
    asyncio.run(check_startup_fallback_holds_for_configured_messages())
    asyncio.run(check_groq_request())
    asyncio.run(check_protocol())
    asyncio.run(check_game_chat())
    asyncio.run(check_plan_waits_for_result())
    asyncio.run(check_fast_steps())
    print("AIplayer protocol checks passed")
