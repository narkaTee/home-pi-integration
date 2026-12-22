"""Script the Pi peer at the outbound WebSocket boundary."""

import json
from collections import deque
from dataclasses import dataclass
from typing import Any, Self

from aiohttp import WSMessage, WSMsgType

SESSION_ID = "pi-session"


class PiSocket:
    """Record outgoing commands and return scripted incoming frames."""

    def __init__(self, *frames: dict | WSMessage) -> None:
        self.frames = deque(frames)
        self.commands: list[dict] = []

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *exc: object) -> None:
        pass

    async def send_json(self, command: dict) -> None:
        self.commands.append(command)

    async def receive(self) -> WSMessage:
        assert self.frames, "Home Pi read more frames than the test peer sent"
        frame = self.frames.popleft()
        if isinstance(frame, WSMessage):
            return frame
        return WSMessage(WSMsgType.TEXT, json.dumps(frame), "")


def response(
    request_id: int | str, result: Any = None, *, error: str | None = None
) -> dict:
    """Return a Pi command response."""
    frame = {"kind": "response", "id": str(request_id), "ok": error is None}
    if error is not None:
        return {**frame, "error": error}
    return {**frame, "result": result}


def event(profile_id: str, kind: str, **payload: Any) -> dict:
    """Return an event scoped to the scripted Pi session."""
    return {
        "kind": "event",
        "type": kind,
        "profileId": profile_id,
        "sessionId": SESSION_ID,
        "event": payload,
    }


@dataclass(frozen=True)
class ToolCall:
    """A Home Assistant tool the Pi peer should call during a turn."""

    name: str
    arguments: dict
    call_id: str = "tool-call"


@dataclass(frozen=True)
class PiTurn:
    """Script the behavior of one turn, independent of wire IDs."""

    final_text: str
    intermediate_text: str = ""
    tool_call: ToolCall | None = None


class PiPeer(PiSocket):
    """Respond to commands for one saved session across socket connections."""

    def __init__(self, *turns: PiTurn) -> None:
        super().__init__()
        self._turns = deque(turns)
        self._profile_id: str | None = None
        self._attached = False
        self._messages: list[dict] = []
        self._pending: tuple[str, PiTurn, ToolCall] | None = None

    async def __aenter__(self) -> Self:
        self._attached = False
        return self

    async def send_json(self, command: dict) -> None:
        await super().send_json(command)
        op, request_id, profile_id = (command[key] for key in ("op", "id", "profileId"))
        if op == "create":
            assert self._profile_id is None, "The test peer supports one saved session"
            self._profile_id = profile_id
            self.frames.append(response(request_id, {"sessionId": SESSION_ID}))
            return

        assert profile_id == self._profile_id and command.get("sessionId") == SESSION_ID
        if op == "attach":
            self._attached = True
            self.frames.append(
                response(request_id, {"messages": self._messages.copy()})
            )
        elif op == "turn":
            assert self._attached and self._pending is None
            assert self._turns, "Home Pi sent an unscripted turn"
            turn = self._turns.popleft()
            self.frames.append(response(request_id))
            if turn.intermediate_text:
                self._assistant_text(profile_id, turn.intermediate_text, "toolUse")
            if (tool := turn.tool_call) is not None:
                self._pending = (request_id, turn, tool)
                self.frames.append(
                    {
                        "kind": "tool_call",
                        "profileId": profile_id,
                        "sessionId": SESSION_ID,
                        "turnId": request_id,
                        "callId": tool.call_id,
                        "name": tool.name,
                        "arguments": tool.arguments,
                    }
                )
            else:
                self._finish_turn(profile_id, turn)
        elif op == "tool_result":
            assert self._pending is not None, "Home Pi sent an unexpected tool result"
            turn_id, turn, tool = self._pending
            assert command["turnId"] == turn_id and command["callId"] == tool.call_id
            self._pending = None
            self.frames.append(response(request_id))
            self._finish_turn(profile_id, turn)
        else:
            raise AssertionError(f"Unexpected Pi command: {op}")

    def _finish_turn(self, profile_id: str, turn: PiTurn) -> None:
        self._assistant_text(profile_id, turn.final_text, "stop")
        self.frames.append(event(profile_id, "turn_finished", status="completed"))

    def _assistant_text(self, profile_id: str, text: str, stop_reason: str) -> None:
        self._messages.append(
            {
                "role": "assistant",
                "stopReason": stop_reason,
                "content": [{"type": "text", "text": text}],
            }
        )
        self.frames.append(
            event(
                profile_id,
                "session_event",
                type="message_update",
                assistantMessageEvent={"type": "text_delta", "delta": text},
            )
        )
