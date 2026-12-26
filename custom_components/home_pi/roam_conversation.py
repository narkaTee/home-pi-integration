"""Provide a text-only Assist conversation backed by a paired Pi Roam profile."""

from typing import Literal
from urllib.parse import quote

from aiohttp import ClientError, ClientTimeout
from homeassistant.components import conversation
from homeassistant.config_entries import ConfigEntry, ConfigSubentry
from homeassistant.const import MATCH_ALL
from homeassistant.core import HomeAssistant
from homeassistant.helpers import intent
from homeassistant.helpers.aiohttp_client import async_get_clientsession


class PiRoamConversation(conversation.ConversationEntity):
    """Send Assist chat turns to the one paired profile, without HA tools."""

    _attr_has_entity_name = True

    def __init__(
        self, hass: HomeAssistant, entry: ConfigEntry, subentry: ConfigSubentry
    ) -> None:
        self._attr_unique_id = subentry.subentry_id
        self._attr_name = subentry.title
        workspace = quote(subentry.data["workspace_id"], safe="")
        profile = quote(subentry.data["profile_id"], safe="")
        self._endpoint = (
            f"{entry.data['url']}/x/home-pi/profiles/{workspace}/{profile}/conversation"
        )
        self._headers = {"Authorization": f"Bearer {subentry.data['roam_token']}"}
        self._client = async_get_clientsession(hass)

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
            async with self._client.post(
                self._endpoint,
                json={"messages": history},
                headers=self._headers,
                allow_redirects=False,
                timeout=ClientTimeout(total=90),
            ) as response:
                if response.status in {401, 403, 404}:
                    return self._error(
                        user_input,
                        chat_log,
                        "Pi Roam no longer grants access to this profile. Check sharing or pair it again.",
                    )
                if response.status != 200:
                    return self._error(
                        user_input, chat_log, "Pi Roam could not complete the turn."
                    )
                answer = await response.json()
        except ClientError, TimeoutError, ValueError:
            return self._error(
                user_input,
                chat_log,
                "Could not reach Pi Roam or the request timed out.",
            )
        if (
            not isinstance(answer, dict)
            or answer.get("kind") != "reply"
            or not isinstance(text := answer.get("text"), str)
            or not text.strip()
        ):
            reason = answer.get("kind") if isinstance(answer, dict) else None
            message = {
                "not_configured": "The Pi Roam profile is not configured for conversation.",
                "model_unavailable": "Pi Roam could not use this profile's model. Check the provider and model in the profile settings.",
            }.get(reason, "The Pi Roam provider did not return a reply.")
            return self._error(user_input, chat_log, message)
        chat_log.async_add_assistant_content_without_tools(
            conversation.AssistantContent(agent_id=self.entity_id, content=text)
        )
        return conversation.async_get_result_from_chat_log(user_input, chat_log)

    @staticmethod
    def _error(user_input, chat_log, message):
        response = intent.IntentResponse(language=user_input.language)
        response.async_set_error(intent.IntentResponseErrorCode.UNKNOWN, message)
        return conversation.ConversationResult(
            response=response, conversation_id=chat_log.conversation_id
        )
