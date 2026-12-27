"""Client for the Home Pi session socket."""

from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Protocol

from aiohttp import WSMessage, WSMsgType
from homeassistant.components.conversation import AssistantContentDeltaDict
from homeassistant.util.json import JsonObjectType, JsonValueType

from .session_protocol import (
    AssistToolOffer,
    AssistToolResult,
    ImageCommand,
    Response,
    ServerFrame,
    SessionCommand,
    TurnCommand,
    TurnImage,
    is_pi_event,
    is_server_frame,
    is_session_command,
    is_session_id,
    is_turn_outcome,
)


class SessionError(Exception):
    """A session operation failed."""


class InvalidAssistOffer(SessionError):
    """The server rejected the tool definitions for this Assist turn."""


class SessionTransport(Protocol):
    """WebSocket operations required by the session client."""

    async def send_json(self, data: dict[str, object], /) -> None: ...

    async def receive(self) -> WSMessage: ...


class SessionSocket:
    """Use a socket for one turn, without replaying commands."""

    def __init__(self, socket: SessionTransport, profile_id: str) -> None:
        self.socket = socket
        self.profile_id = profile_id
        self.request_id = 0

    async def _send(self, command: SessionCommand) -> str:
        self.request_id += 1
        request_id = str(self.request_id)
        frame = {"id": request_id, "profileId": self.profile_id, **command}
        if not is_session_command(frame):
            raise SessionError("Invalid Home Pi command")
        await self.socket.send_json(frame)
        return request_id

    async def _receive(self) -> ServerFrame:
        message = await self.socket.receive()
        if message.type != WSMsgType.TEXT:
            raise SessionError("Connection to Home Pi closed")
        try:
            frame: JsonValueType = message.json()
        except ValueError as err:
            raise SessionError("Invalid Home Pi response") from err
        if not is_server_frame(frame):
            raise SessionError("Invalid Home Pi response")
        return frame

    @staticmethod
    def _result(frame: Response) -> JsonValueType:
        if frame["ok"] is False:
            if frame["error"] == "INVALID_INPUT" and (detail := frame.get("detail")):
                raise InvalidAssistOffer(detail)
            raise SessionError(frame["error"])
        return frame.get("result")

    async def _request(self, command: SessionCommand) -> JsonValueType:
        request_id = await self._send(command)
        while True:
            frame = await self._receive()
            if frame["kind"] == "response" and frame["id"] == request_id:
                return self._result(frame)

    async def create_session(self) -> str:
        """Create a Pi session and return its ID."""
        created = await self._request({"op": "create"})
        if not isinstance(created, dict) or not is_session_id(
            session_id := created.get("sessionId")
        ):
            raise SessionError("Invalid Home Pi session")
        return session_id

    async def attach(self, session_id: str) -> list[JsonValueType]:
        """Attach to a session and return its saved messages."""
        snapshot = await self._request({"op": "attach", "sessionId": session_id})
        if not isinstance(snapshot, dict) or not isinstance(
            messages := snapshot.get("messages"), list
        ):
            raise SessionError("Invalid Home Pi session transcript")
        return messages

    async def generate_image(
        self, text: str, images: list[TurnImage] | None = None
    ) -> JsonValueType:
        """Request an image without starting a chat turn."""
        command: ImageCommand = {"op": "generate_image", "text": text}
        if images:
            command["images"] = images
        return await self._request(command)

    async def turn(
        self,
        session_id: str,
        text: str,
        *,
        images: list[TurnImage] | None = None,
        system_prompt: str | None = None,
        assist: AssistToolOffer | None = None,
        call_tool: Callable[[str, JsonObjectType], Awaitable[AssistToolResult]]
        | None = None,
    ) -> AsyncIterator[AssistantContentDeltaDict]:
        """Yield assistant deltas and handle tool calls for this turn only."""
        command: TurnCommand = {"op": "turn", "sessionId": session_id, "text": text}
        if system_prompt is not None:
            command["systemPrompt"] = system_prompt
        if assist is not None:
            command["assist"] = assist
        if images:
            command["images"] = images
        request_id = await self._send(command)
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
            if frame["kind"] == "response":
                if frame["id"] == request_id:
                    self._result(frame)
                    accepted = True
                continue
            if frame["kind"] == "tool_call":
                call_id = frame["callId"]
                name = frame["name"]
                if (
                    call_tool is None
                    or frame["turnId"] != request_id
                    or frame["profileId"] != self.profile_id
                    or frame["sessionId"] != session_id
                    or call_id in seen_calls
                    or name not in names
                ):
                    raise SessionError("Unexpected Home Assistant tool call")
                seen_calls.add(call_id)
                result = await call_tool(name, frame["arguments"])
                await self._send(
                    {
                        "op": "tool_result",
                        "sessionId": session_id,
                        "turnId": request_id,
                        "callId": call_id,
                        "result": result,
                    }
                )
                continue
            if (
                frame["profileId"] != self.profile_id
                or frame.get("sessionId") != session_id
            ):
                continue
            event = frame.get("event")
            if frame["type"] == "turn_finished":
                if not is_turn_outcome(event):
                    raise SessionError("Invalid Home Pi turn outcome")
                outcome = event
            elif frame["type"] == "session_event":
                if not is_pi_event(event):
                    raise SessionError("Invalid Home Pi session event")
                if event["type"] == "message_update":
                    delta = event.get("assistantMessageEvent")
                    if (
                        delta
                        and delta["type"] == "text_delta"
                        and (text_delta := delta.get("delta"))
                    ):
                        streamed_text = True
                        had_text = True
                        yield {"content": text_delta}
                elif event["type"] == "message_end":
                    message = event.get("message")
                    if not message or message["role"] != "assistant":
                        continue
                    content = message.get("content")
                    if (
                        not streamed_text
                        and message.get("stopReason") not in ("error", "aborted")
                        and isinstance(content, list)
                    ):
                        for block in content:
                            if block["type"] == "text" and (
                                block_text := block.get("text")
                            ):
                                had_text = True
                                yield {"content": block_text}
                    streamed_text = False
        if outcome["status"] != "completed":
            raise SessionError("Pi stopped before completing the response")
        if not had_text:
            yield {"content": ""}
