"""Stream Home Pi responses into Assist."""

import asyncio
from typing import Literal

import aiohttp
from homeassistant.components import conversation
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import MATCH_ALL
from homeassistant.core import HomeAssistant
from homeassistant.helpers import chat_session, intent
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .session import SessionError, SessionSocket


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    async_add_entities([HomePiConversation(hass, entry)])


class HomePiConversation(conversation.ConversationEntity):
    """Use a selected Pi profile as an Assist conversation agent."""

    _attr_has_entity_name = True
    _attr_supports_streaming = True

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self._attr_unique_id = f"{entry.entry_id}_assistant"
        self._profile_id = entry.data.get("profile_id", "default")
        self._attr_name = f"Home Pi ({self._profile_id})"
        self._url = entry.data.get("url")
        self._client = async_get_clientsession(hass)
        self._sessions: dict[str, str] = {}

    @property
    def supported_languages(self) -> list[str] | Literal["*"]:
        return MATCH_ALL

    async def _async_handle_message(
        self, user_input: conversation.ConversationInput, chat_log: conversation.ChatLog
    ) -> conversation.ConversationResult:
        session_id = self._sessions.get(chat_log.conversation_id)
        if session_id is None and any(item.role == "assistant" for item in chat_log.content):
            return self._error(user_input, chat_log, "Pi session was lost. Start a new conversation.")
        if not self._url:
            return self._error(user_input, chat_log, "Set up Home Pi again with the app URL.")
        try:
            async with (
                asyncio.timeout(90),
                self._client.ws_connect(f"{self._url.rstrip('/')}/api/sessions/ws") as ws,
            ):
                session = SessionSocket(ws, self._profile_id)
                if session_id is None:
                    created = await session.request("create")
                    if not isinstance(created, dict) or not isinstance(created.get("sessionId"), str):
                        raise SessionError("Invalid Home Pi session")
                    session_id = created["sessionId"]
                    self._sessions[chat_log.conversation_id] = session_id
                    # HA owns chat lifetime; remove the mapping when the chat expires.
                    with chat_session.async_get_chat_session(self.hass, chat_log.conversation_id) as chat:
                        conversation_id = chat_log.conversation_id
                        chat.async_on_cleanup(lambda: self._sessions.pop(conversation_id, None))
                await session.request("attach", sessionId=session_id)
                async for _ in chat_log.async_add_delta_content_stream(
                    self.entity_id, session.turn(session_id, user_input.text)
                ):
                    pass
                return conversation.async_get_result_from_chat_log(user_input, chat_log)
        except SessionError as err:
            if str(err) == "SESSION_LOST":
                return self._error(user_input, chat_log, "Pi session was lost. Start a new conversation.")
            if str(err) == "NOT_FOUND":
                return self._error(user_input, chat_log, "The configured Home Pi profile was not found.")
            if str(err) == "SESSION_BUSY":
                return self._error(user_input, chat_log, "Pi is already processing a turn.")
            return self._error(user_input, chat_log, "Home Pi could not complete the turn.")
        except (aiohttp.ClientError, TimeoutError, ValueError):
            return self._error(user_input, chat_log, "Home Pi is unavailable.")

    @staticmethod
    def _error(user_input, chat_log, message):
        response = intent.IntentResponse(language=user_input.language)
        response.async_set_error(intent.IntentResponseErrorCode.UNKNOWN, message)
        return conversation.ConversationResult(response=response, conversation_id=chat_log.conversation_id)
