"""Stream Home Pi responses into Assist."""

import asyncio
from typing import Literal

import aiohttp
from homeassistant.components import conversation
from homeassistant.config_entries import ConfigSubentry
from homeassistant.const import CONF_PROMPT, MATCH_ALL
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import chat_session, intent, llm
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .assist_tools import ASSIST_TOOL_PREFIX_HINT, AssistTools
from .bridge_health import HomePiConfigEntry
from .const import CONVERSATION, PI_ROAM
from .roam_conversation import PiRoamConversation
from .session import InvalidAssistOffer, SessionError, SessionSocket


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HomePiConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    agent_type = (
        PiRoamConversation
        if entry.data.get("backend") == PI_ROAM
        else HomePiConversation
    )
    for subentry in entry.get_subentries_of_type(CONVERSATION):
        async_add_entities(
            [agent_type(hass, entry, subentry)],
            config_subentry_id=subentry.subentry_id,
        )


class HomePiConversation(conversation.ConversationEntity):
    """Use a selected Pi profile as an Assist conversation agent."""

    _attr_has_entity_name = True
    _attr_supports_streaming = True

    def __init__(
        self, hass: HomeAssistant, entry: HomePiConfigEntry, subentry: ConfigSubentry
    ) -> None:
        self._attr_unique_id = subentry.subentry_id
        self._profile_id = subentry.data["profile_id"]
        self._system_prompt_template = subentry.data.get(CONF_PROMPT)
        self._attr_name = subentry.title
        self._url = entry.data.get("url")
        self._bridge_token = entry.data.get("assist_bridge_token")
        self._bridge_health = entry.runtime_data
        if self._bridge_token:
            self._attr_supported_features = (
                conversation.ConversationEntityFeature.CONTROL
            )
        self._client = async_get_clientsession(hass)
        self._sessions: dict[str, str] = {}

    @property
    def supported_languages(self) -> list[str] | Literal["*"]:
        return MATCH_ALL

    async def _async_handle_message(
        self, user_input: conversation.ConversationInput, chat_log: conversation.ChatLog
    ) -> conversation.ConversationResult:
        session_id = self._sessions.get(chat_log.conversation_id)
        if session_id is None and any(
            item.role == "assistant" and item.agent_id == self.entity_id
            for item in chat_log.content
        ):
            return self._error(
                user_input, chat_log, "Pi session was lost. Start a new conversation."
            )
        if not (url := self._url):
            return self._error(
                user_input, chat_log, "Set up Home Pi again with the app URL."
            )
        try:
            async with asyncio.timeout(90):
                return await self._async_run_turn(url, user_input, chat_log, session_id)
        except conversation.ConverseError as err:
            return err.as_conversation_result()
        except InvalidAssistOffer as err:
            return self._error(
                user_input, chat_log, f"Home Pi rejected the Assist tool offer. {err}"
            )
        except SessionError as err:
            if str(err) == "SESSION_LOST":
                return self._error(
                    user_input,
                    chat_log,
                    "Pi session was lost. Start a new conversation.",
                )
            if str(err) == "NOT_FOUND":
                return self._error(
                    user_input,
                    chat_log,
                    "The configured Home Pi profile was not found.",
                )
            if str(err) == "SESSION_BUSY":
                return self._error(
                    user_input, chat_log, "Pi is already processing a turn."
                )
            if str(err) == "FORBIDDEN" and self._bridge_token:
                if self._bridge_health is not None:
                    self._bridge_health.async_request_check()
                return self._error(
                    user_input,
                    chat_log,
                    "Home Pi rejected the Assist tool bridge token.",
                )
            return self._error(
                user_input, chat_log, "Home Pi could not complete the turn."
            )
        except aiohttp.ClientError, HomeAssistantError, TimeoutError, ValueError:
            return self._error(
                user_input, chat_log, "Home Pi could not confirm the result."
            )

    async def _async_run_turn(
        self,
        url: str,
        user_input: conversation.ConversationInput,
        chat_log: conversation.ChatLog,
        session_id: str | None,
    ) -> conversation.ConversationResult:
        headers = {}
        tools = None
        system_prompt = None
        if self._bridge_token:
            headers["Authorization"] = f"Bearer {self._bridge_token}"
            await chat_log.async_provide_llm_data(
                user_input.as_llm_context("home_pi"),
                llm.LLM_API_ASSIST,
                user_llm_prompt=self._system_prompt_template,
                user_extra_system_prompt=user_input.extra_system_prompt,
            )
            if chat_log.llm_api is not None:
                tools = AssistTools(chat_log.llm_api)
            system_content = chat_log.content[0]
            if system_content.role != "system":
                raise SessionError("Home Assistant did not provide a system prompt")
            system_prompt = system_content.content
            if tools and tools.tools:
                system_prompt = f"{system_prompt}\n{ASSIST_TOOL_PREFIX_HINT}"
        async with self._client.ws_connect(
            f"{url.rstrip('/')}/api/sessions/ws",
            headers=headers,
        ) as ws:
            session = SessionSocket(ws, self._profile_id)
            if session_id is None:
                session_id = await session.create_session()
                conversation_id = chat_log.conversation_id
                self._sessions[conversation_id] = session_id

                def cleanup_session() -> None:
                    self._sessions.pop(conversation_id, None)

                # HA owns chat lifetime; remove the mapping when the chat expires.
                with chat_session.async_get_chat_session(
                    self.hass, conversation_id
                ) as chat:
                    chat.async_on_cleanup(cleanup_session)
            await session.attach(session_id)
            async for _ in chat_log.async_add_delta_content_stream(
                self.entity_id,
                session.turn(
                    session_id,
                    user_input.text,
                    system_prompt=system_prompt,
                    assist=tools.offer() if tools else None,
                    call_tool=tools.call if tools else None,
                ),
            ):
                pass
            return conversation.async_get_result_from_chat_log(user_input, chat_log)

    @staticmethod
    def _error(user_input, chat_log, message):
        response = intent.IntentResponse(language=user_input.language)
        response.async_set_error(intent.IntentResponseErrorCode.UNKNOWN, message)
        return conversation.ConversationResult(
            response=response, conversation_id=chat_log.conversation_id
        )
