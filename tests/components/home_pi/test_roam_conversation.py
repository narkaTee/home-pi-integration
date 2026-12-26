"""Test the Pi Roam Assist socket protocol."""

import json
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest
from aiohttp import WSMessage, WSMsgType

from custom_components.home_pi.roam_conversation import RoamRunError, _run, _validator


@pytest.mark.parametrize(
    "case",
    json.loads(
        (
            Path(__file__).resolve().parents[3] / "packages/protocol/test/fixtures.json"
        ).read_text()
    ),
    ids=lambda case: case["name"],
)
def test_shared_wire_schema(case: dict) -> None:
    """Accept and reject the same frames as the TypeScript validator."""
    assert _validator(case["type"]).is_valid(case["frame"]) is case["valid"]


@pytest.mark.parametrize("outcome", ["reply", "duplicate", "provider_failed"])
async def test_assist_socket_calls_tool_once(outcome: str) -> None:
    """Return actual tool results and never execute a duplicate call."""
    socket = MagicMock()
    socket.send_json = AsyncMock()
    tools = MagicMock()
    tools.tools = {"ha__intent__HassTurnOn": object()}
    tools.offer.return_value = {"prompt": "Assist", "tools": []}
    tools.call = AsyncMock(return_value={"data": {"ok": True}, "error": False})
    call = {
        "kind": "tool_call",
        "callId": "1",
        "name": "ha__intent__HassTurnOn",
        "arguments": {"name": "Bed Light"},
    }
    reply = {"kind": "reply", "text": "The bed light is on."}
    socket.receive = AsyncMock(
        side_effect=[
            WSMessage(WSMsgType.TEXT, json.dumps(m), None)
            for m in (
                call,
                {
                    "reply": reply,
                    "duplicate": call,
                    "provider_failed": {"kind": "provider_failed"},
                }[outcome],
            )
        ]
    )
    history = [{"role": "user", "text": "Turn on the bed light"}]
    if outcome != "reply":
        with pytest.raises(RoamRunError):
            await _run(socket, "ha-chat-1", history, tools)
    else:
        assert await _run(socket, "ha-chat-1", history, tools) == reply
    tools.call.assert_awaited_once_with(call["name"], call["arguments"])
    assert socket.send_json.call_args.args[0] == {
        "kind": "tool_result",
        "callId": "1",
        "data": {"ok": True},
        "error": False,
    }


@pytest.mark.parametrize("frame", [{"kind": []}, {"kind": "reply", "text": 17}])
async def test_malformed_reply(frame: dict) -> None:
    """Reject invalid replies without trying to execute a tool."""
    socket = MagicMock()
    socket.send_json = AsyncMock()
    socket.receive = AsyncMock(
        return_value=WSMessage(WSMsgType.TEXT, json.dumps(frame), None)
    )
    tools = MagicMock()
    tools.offer.return_value = {"prompt": "", "tools": []}
    with pytest.raises(RoamRunError):
        await _run(socket, "ha-chat-1", [{"role": "user", "text": "Hi"}], tools)
    tools.call.assert_not_called()


async def test_frame_limit_discards_old_history_first() -> None:
    """Keep the current request even when older non-ASCII context is large."""
    socket = MagicMock()
    socket.send_json = AsyncMock()
    socket.receive = AsyncMock(
        return_value=WSMessage(WSMsgType.TEXT, '{"kind":"reply","text":"OK"}', None)
    )
    tools = MagicMock()
    tools.offer.return_value = {"prompt": "", "tools": []}
    history = [{"role": "user", "text": "🍐" * 8_000}] * 12
    current = {"role": "user", "text": "Turn on the Bed Light"}
    await _run(socket, "ha-chat-1", [*history, current], tools)
    frame = socket.send_json.call_args.args[0]
    assert frame["conversationId"] == "ha-chat-1"
    sent = frame["messages"]
    assert sent[-1] == current
    assert len(sent) < len(history) + 1
