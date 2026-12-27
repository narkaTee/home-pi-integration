"""Client for the Home Pi session socket."""

from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any, TypedDict

from aiohttp import ClientWebSocketResponse, WSMsgType


class TurnImage(TypedDict):
    """Base64 image in a Home Pi turn command."""

    mimeType: str
    data: str


class SessionError(Exception):
    """A session operation failed."""


class InvalidAssistOffer(SessionError):
    """The server rejected the tool definitions for this Assist turn."""


class SessionSocket:
    """Use a socket for one Assist turn, without replaying commands."""

    def __init__(self, socket: ClientWebSocketResponse, profile_id: str) -> None:
        self.socket = socket
        self.profile_id = profile_id
        self.request_id = 0

    async def _send(self, op: str, **fields: Any) -> str:
        self.request_id += 1
        request_id = str(self.request_id)
        await self.socket.send_json(
            {"id": request_id, "op": op, "profileId": self.profile_id, **fields}
        )
        return request_id

    async def _receive(self) -> dict:
        message = await self.socket.receive()
        if message.type != WSMsgType.TEXT:
            raise SessionError("Connection to Home Pi closed")
        frame = message.json()
        if not isinstance(frame, dict):
            raise SessionError("Invalid Home Pi response")
        return frame

    @staticmethod
    def _result(frame: dict) -> Any:
        if frame.get("ok") is not True:
            error = frame.get("error")
            detail = frame.get("detail")
            if error == "INVALID_INPUT" and isinstance(detail, str) and detail:
                raise InvalidAssistOffer(detail)
            raise SessionError(error or "Session command failed")
        return frame.get("result")

    async def request(self, op: str, **fields: Any) -> Any:
        request_id = await self._send(op, **fields)
        while True:
            frame = await self._receive()
            if frame.get("kind") == "response" and frame.get("id") == request_id:
                return self._result(frame)

    async def create_session(self) -> str:
        """Create a Pi session and return its ID."""
        created = await self.request("create")
        if not isinstance(created, dict) or not isinstance(
            session_id := created.get("sessionId"), str
        ):
            raise SessionError("Invalid Home Pi session")
        return session_id

    async def turn(
        self,
        session_id: str,
        text: str,
        *,
        images: list[TurnImage] | None = None,
        system_prompt: str | None = None,
        assist: dict | None = None,
        call_tool: Callable[[str, dict], Awaitable[dict]] | None = None,
    ) -> AsyncIterator[dict]:
        """Yield assistant deltas and handle tool calls for this turn only."""
        fields: dict[str, Any] = {}
        if system_prompt is not None:
            fields["systemPrompt"] = system_prompt
        if assist is not None:
            fields["assist"] = assist
        if images:
            fields["images"] = images
        request_id = await self._send("turn", sessionId=session_id, text=text, **fields)
        seen_calls: set[str] = set()
        names = (
            {tool["name"] for tool in assist["tools"]} if assist is not None else set()
        )
        yield {"role": "assistant"}
        accepted = False
        outcome = None
        streamed_text = False
        had_text = False
        while not accepted or outcome is None:
            frame = await self._receive()
            if frame.get("kind") == "response" and frame.get("id") == request_id:
                self._result(frame)
                accepted = True
                continue
            if frame.get("kind") == "tool_call":
                call_id = frame.get("callId")
                name = frame.get("name")
                args = frame.get("arguments")
                if (
                    call_tool is None
                    or frame.get("turnId") != request_id
                    or frame.get("profileId") != self.profile_id
                    or frame.get("sessionId") != session_id
                    or not isinstance(call_id, str)
                    or call_id in seen_calls
                    or not isinstance(name, str)
                    or name not in names
                    or not isinstance(args, dict)
                ):
                    raise SessionError("Unexpected Home Assistant tool call")
                seen_calls.add(call_id)
                result = await call_tool(name, args)
                await self._send(
                    "tool_result",
                    sessionId=session_id,
                    turnId=request_id,
                    callId=call_id,
                    result=result,
                )
                continue
            if (
                frame.get("kind") != "event"
                or frame.get("profileId") != self.profile_id
                or frame.get("sessionId") != session_id
            ):
                continue
            event = frame.get("event") or {}
            if frame.get("type") == "turn_finished":
                outcome = event
            elif frame.get("type") == "session_event":
                if event.get("type") == "message_update":
                    delta = event.get("assistantMessageEvent") or {}
                    if delta.get("type") == "text_delta" and delta.get("delta"):
                        streamed_text = True
                        had_text = True
                        yield {"content": delta["delta"]}
                elif event.get("type") == "message_end":
                    message = event.get("message") or {}
                    if message.get("role") != "assistant":
                        continue
                    if not streamed_text and message.get("stopReason") not in (
                        "error",
                        "aborted",
                    ):
                        for block in message.get("content") or []:
                            if block.get("type") == "text" and block.get("text"):
                                had_text = True
                                yield {"content": block["text"]}
                    streamed_text = False
        if outcome.get("status") != "completed":
            raise SessionError("Pi stopped before completing the response")
        if not had_text:
            yield {"content": ""}
