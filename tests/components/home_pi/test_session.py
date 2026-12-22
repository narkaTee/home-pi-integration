"""Unit tests for the Python session protocol client."""

import pytest
from aiohttp import WSMessage, WSMsgType

from custom_components.home_pi.session import SessionError, SessionSocket

from .pi_socket import SESSION_ID, PiSocket, event, response


async def test_request_skips_unrelated_frames() -> None:
    """An event or another request's response is not a command result."""
    socket = PiSocket(
        event("conversation", "session_updated"),
        response(2),
        response(1, {"sessionId": SESSION_ID}),
    )
    assert await SessionSocket(socket, "conversation").request("create") == {
        "sessionId": SESSION_ID
    }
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
        await SessionSocket(socket, "conversation").request("create")
    assert len(socket.commands) == 1
