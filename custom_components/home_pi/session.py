"""Client for the Home Pi session socket."""

from collections.abc import AsyncIterator
from typing import Any

from aiohttp import ClientWebSocketResponse, WSMsgType


class SessionError(Exception):
    """A session operation failed."""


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
            raise SessionError(frame.get("error") or "Session command failed")
        return frame.get("result")

    async def request(self, op: str, **fields: Any) -> Any:
        request_id = await self._send(op, **fields)
        while True:
            frame = await self._receive()
            if frame.get("kind") == "response" and frame.get("id") == request_id:
                return self._result(frame)

    async def turn(self, session_id: str, text: str) -> AsyncIterator[dict]:
        """Yield assistant deltas, even if they precede the command response."""
        request_id = await self._send("turn", sessionId=session_id, text=text)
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
                    if not streamed_text and message.get("stopReason") not in ("error", "aborted"):
                        for block in message.get("content") or []:
                            if block.get("type") == "text" and block.get("text"):
                                had_text = True
                                yield {"content": block["text"]}
                    streamed_text = False
        if outcome.get("status") != "completed":
            raise SessionError("Pi stopped before completing the response")
        if not had_text:
            yield {"content": ""}
