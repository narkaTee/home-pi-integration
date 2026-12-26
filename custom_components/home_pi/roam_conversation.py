"""Provide Assist conversation and tools through a paired Pi Roam profile."""

import asyncio
import json
from typing import Literal
from urllib.parse import quote

from aiohttp import (
    ClientError,
    ClientHandlerType,
    ClientRequest,
    ClientResponse,
    ClientWebSocketResponse,
    WSMsgType,
    WSServerHandshakeError,
)
from homeassistant.components import conversation
from homeassistant.config_entries import ConfigEntry, ConfigSubentry
from homeassistant.const import MATCH_ALL
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import intent, llm
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from jsonschema import Draft7Validator

from .assist_tools import AssistTools
from .roam_assist_schema import ROAM_ASSIST_SCHEMA

MAX_ASSIST_FRAME_BYTES = 256 * 1024


def _validator(name: str) -> Draft7Validator:
    return Draft7Validator({**ROAM_ASSIST_SCHEMA, "$ref": f"#/definitions/{name}"})


_RUN = _validator("RoamAssistRun")
_ANSWER = _validator("RoamAssistAnswer")
_TOOL_CALL = _validator("RoamAssistToolCall")
_TOOL_RESULT = _validator("RoamAssistToolResult")


class RoamRunError(Exception):
    """The socket did not return a valid run result."""


async def _no_redirect(
    request: ClientRequest, handler: ClientHandlerType
) -> ClientResponse:
    response = await handler(request)
    if 300 <= response.status < 400:
        response.release()
        raise RoamRunError
    return response


def _encode_frame(frame: dict) -> str:
    return json.dumps(frame, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


async def _run(
    socket: ClientWebSocketResponse,
    conversation_id: str,
    history: list[dict],
    tools: AssistTools,
) -> dict:
    offer = tools.offer()
    # Keep the current user message. Older chat context is expendable if the
    # Assist prompt, tool schemas and history exceed the wire limit together.
    for first in range(len(history)):
        frame = {
            "kind": "run",
            "conversationId": conversation_id,
            "messages": history[first:],
            **offer,
        }
        if len(_encode_frame(frame).encode()) <= MAX_ASSIST_FRAME_BYTES:
            if not _RUN.is_valid(frame):
                raise RoamRunError
            await socket.send_json(frame, dumps=_encode_frame)
            break
    else:
        raise RoamRunError
    seen: set[str] = set()
    while True:
        frame = await socket.receive()
        if frame.type is not WSMsgType.TEXT:
            raise RoamRunError
        message = frame.json()
        if _ANSWER.is_valid(message):
            if message["kind"] == "reply":
                if not message["text"].strip():
                    raise RoamRunError
            elif seen:
                raise RoamRunError
            return message
        if not _TOOL_CALL.is_valid(message):
            raise RoamRunError
        name = message["name"]
        call_id = message["callId"]
        args = message["arguments"]
        if call_id in seen or len(seen) >= 8 or name not in tools.tools:
            raise RoamRunError
        seen.add(call_id)
        result = await tools.call(name, args)
        reply = {"kind": "tool_result", "callId": call_id, **result}
        if not _TOOL_RESULT.is_valid(reply) or (
            len(_encode_frame(reply).encode()) > MAX_ASSIST_FRAME_BYTES
        ):
            raise RoamRunError
        await socket.send_json(reply, dumps=_encode_frame)
        if result["error"] and str(result["data"].get("error", "")).startswith(
            "Action outcome is unknown"
        ):
            raise RoamRunError


class PiRoamConversation(conversation.ConversationEntity):
    """Send Assist requests and bridge tools to the one paired profile."""

    _attr_has_entity_name = True
    _attr_supported_features = conversation.ConversationEntityFeature.CONTROL

    def __init__(
        self, hass: HomeAssistant, entry: ConfigEntry, subentry: ConfigSubentry
    ) -> None:
        self._attr_unique_id = subentry.subentry_id
        self._attr_name = subentry.title
        workspace = quote(subentry.data["workspace_id"], safe="")
        profile = quote(subentry.data["profile_id"], safe="")
        self._endpoint = f"{entry.data['url']}/x/home-pi/profiles/{workspace}/{profile}/conversation/ws"
        self._headers = {"Authorization": f"Bearer {subentry.data['roam_token']}"}
        self._hass = hass

    @property
    def supported_languages(self) -> list[str] | Literal["*"]:
        return MATCH_ALL

    async def _async_handle_message(
        self, user_input: conversation.ConversationInput, chat_log: conversation.ChatLog
    ) -> conversation.ConversationResult:
        if not user_input.text.strip() or len(user_input.text) > 8_000:
            return self._error(
                user_input,
                chat_log,
                "Enter a nonempty message of at most 8,000 characters.",
            )
        history = [
            {"role": item.role, "text": item.content[:8_000]}
            for item in chat_log.content
            if item.content
            and (
                item.role == "user"
                or (item.role == "assistant" and item.agent_id == self.entity_id)
            )
        ][-25:]
        try:
            tools = AssistTools(
                await llm.async_get_api(
                    self.hass, llm.LLM_API_ASSIST, user_input.as_llm_context("home_pi")
                )
            )
            async with (
                async_create_clientsession(
                    self._hass, auto_cleanup=False, middlewares=(_no_redirect,)
                ) as client,
                asyncio.timeout(90),
                client.ws_connect(
                    self._endpoint,
                    headers=self._headers,
                    max_msg_size=MAX_ASSIST_FRAME_BYTES,
                ) as socket,
            ):
                answer = await _run(socket, chat_log.conversation_id, history, tools)
        except WSServerHandshakeError as err:
            message = (
                "Pi Roam no longer grants access to this profile. Check sharing or pair it again."
                if err.status in {401, 403}
                else "Could not open the Pi Roam conversation connection."
            )
            return self._error(user_input, chat_log, message)
        except ClientError, HomeAssistantError, RoamRunError, TimeoutError, ValueError:
            return self._error(
                user_input,
                chat_log,
                "Pi Roam could not confirm the result. Check Home Assistant before retrying.",
            )
        if answer["kind"] != "reply":
            message = {
                "not_configured": "The Pi Roam profile is not configured for conversation.",
                "model_unavailable": "Pi Roam could not use this profile's model. Check the provider and model in the profile settings.",
                "provider_failed": "The Pi Roam provider did not return a reply.",
            }[answer["kind"]]
            return self._error(user_input, chat_log, message)
        chat_log.async_add_assistant_content_without_tools(
            conversation.AssistantContent(
                agent_id=self.entity_id, content=answer["text"]
            )
        )
        return conversation.async_get_result_from_chat_log(user_input, chat_log)

    @staticmethod
    def _error(user_input, chat_log, message):
        response = intent.IntentResponse(language=user_input.language)
        response.async_set_error(intent.IntentResponseErrorCode.UNKNOWN, message)
        return conversation.ConversationResult(
            response=response, conversation_id=chat_log.conversation_id
        )
