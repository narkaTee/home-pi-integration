"""Unit tests for the Python session protocol client."""

import json
from pathlib import Path

import pytest
from aiohttp import WSMessage, WSMsgType

from custom_components.home_pi.session import SessionError, SessionSocket
from custom_components.home_pi.session_protocol import (
    is_pi_event,
    is_server_frame,
    is_session_command,
    is_turn_outcome,
)

from .pi_socket import SESSION_ID, PiSocket, event, response


@pytest.mark.parametrize(
    "case",
    json.loads(
        (
            Path(__file__).resolve().parents[3]
            / "packages/protocol/test/session-fixtures.json"
        ).read_text()
    ),
    ids=lambda case: case["name"],
)
def test_shared_session_schema(case: dict) -> None:
    """Accept and reject the same wire frames as the TypeScript validators."""
    validators = {
        "command": is_session_command,
        "frame": is_server_frame,
        "pi_event": is_pi_event,
        "outcome": is_turn_outcome,
    }
    assert validators[case["type"]](case["frame"]) is case["valid"]


async def test_request_skips_unrelated_frames() -> None:
    """An event or another request's response is not a command result."""
    socket = PiSocket(
        event("conversation", "session_updated"),
        response(2),
        response(1, {"sessionId": SESSION_ID}),
    )
    assert await SessionSocket(socket, "conversation").create_session() == SESSION_ID
    assert socket.commands == [{"id": "1", "op": "create", "profileId": "conversation"}]


@pytest.mark.parametrize("result", [None, {}, {"sessionId": 123}])
async def test_create_session_rejects_malformed_result(result: dict | None) -> None:
    """A successful command reply must contain a string session ID."""
    socket = PiSocket(response(1, result))
    with pytest.raises(SessionError, match="Invalid Home Pi session"):
        await SessionSocket(socket, "conversation").create_session()


async def test_turn_filters_events_and_deduplicates_streamed_text() -> None:
    """Ignore other profiles and do not emit streamed text again at message end."""
    delta = {"type": "text_delta", "delta": "Hello"}
    socket = PiSocket(
        event("other", "turn_finished", status="failed"),
        event(
            "conversation",
            "session_event",
            type="message_update",
            assistantMessageEvent=delta,
        ),
        event(
            "conversation",
            "session_event",
            type="message_end",
            message={
                "role": "assistant",
                "content": [{"type": "text", "text": "Hello"}],
            },
        ),
        event("conversation", "turn_finished", status="completed"),
        response(1),
    )
    result = [
        part
        async for part in SessionSocket(socket, "conversation").turn(SESSION_ID, "Hi")
    ]
    assert result == [{"role": "assistant"}, {"content": "Hello"}]
    assert not socket.frames


async def test_request_does_not_retry_after_disconnect() -> None:
    """A disconnected socket leaves the outcome unknown and sends no retry."""
    socket = PiSocket(WSMessage(WSMsgType.CLOSED, None, None))
    with pytest.raises(SessionError, match="Connection to Home Pi closed"):
        await SessionSocket(socket, "conversation").create_session()
    assert len(socket.commands) == 1


@pytest.mark.parametrize(
    "frame",
    [
        WSMessage(WSMsgType.TEXT, "not-json", None),
        {"kind": "response", "id": "1", "ok": "true"},
        {"kind": "tool_call", "profileId": "conversation", "sessionId": SESSION_ID},
    ],
)
async def test_rejects_malformed_frames(frame: dict | WSMessage) -> None:
    socket = PiSocket(frame)
    with pytest.raises(SessionError, match="Invalid Home Pi response"):
        await SessionSocket(socket, "conversation").create_session()
    assert len(socket.commands) == 1


@pytest.mark.parametrize(
    ("frame", "error"),
    [
        (
            event("conversation", "turn_finished", status=[]),
            "Invalid Home Pi turn outcome",
        ),
        (
            event(
                "conversation",
                "session_event",
                type="message_update",
                assistantMessageEvent={"type": "text_delta", "delta": 5},
            ),
            "Invalid Home Pi session event",
        ),
    ],
)
async def test_rejects_malformed_turn_payloads(frame: dict, error: str) -> None:
    session = SessionSocket(PiSocket(response(1), frame), "conversation")
    with pytest.raises(SessionError, match=error):
        async for _ in session.turn(SESSION_ID, "Hi"):
            pass
