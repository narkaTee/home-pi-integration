"""Run Home Assistant data generation tasks with a Pi profile."""

import asyncio
import json
from typing import Any

import aiohttp
import probatio
from homeassistant.components import ai_task, conversation
from homeassistant.config_entries import ConfigEntry, ConfigSubentry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import llm
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util.json import json_loads

from .const import AI_TASK_DATA
from .session import SessionError, SessionSocket

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up one AI task entity per task subentry."""
    for subentry in entry.get_subentries_of_type(AI_TASK_DATA):
        async_add_entities(
            [HomePiAITask(hass, entry, subentry)],
            config_subentry_id=subentry.subentry_id,
        )


class HomePiAITask(ai_task.AITaskEntity):
    """Use a selected Pi profile for one-off text and structured data tasks."""

    _attr_has_entity_name = True
    _attr_supported_features = ai_task.AITaskEntityFeature.GENERATE_DATA

    def __init__(
        self, hass: HomeAssistant, entry: ConfigEntry, subentry: ConfigSubentry
    ) -> None:
        self._profile_id = subentry.data["profile_id"]
        self._url = entry.data["url"]
        self._client = async_get_clientsession(hass)
        self._attr_unique_id = subentry.subentry_id
        self._attr_name = subentry.title

    async def _async_generate_data(
        self, task: ai_task.GenDataTask, chat_log: conversation.ChatLog
    ) -> ai_task.GenDataTaskResult:
        if task.attachments:
            raise HomeAssistantError("Home Pi AI tasks do not support attachments yet.")
        if getattr(task, "llm_api", None) is not None:
            raise HomeAssistantError(
                "Home Pi AI tasks do not support Home Assistant tools."
            )

        prompt = task.instructions
        if task.structure is not None:
            try:
                schema = probatio.to_openapi(
                    task.structure,
                    custom_serializer=llm.selector_serializer,
                    openapi_version="3.1.0",
                )
                schema_json = json.dumps(schema)
            except (TypeError, ValueError, probatio.Invalid) as err:
                raise HomeAssistantError(
                    "Home Pi could not convert the requested structure."
                ) from err
            prompt += (
                "\n\nReturn only a JSON object matching this schema. "
                "Do not include Markdown or any text outside the JSON object.\n"
                f"{schema_json}"
            )

        try:
            async with asyncio.timeout(90):
                text = await self._async_run_turn(prompt)
        except SessionError as err:
            if str(err) == "NOT_FOUND":
                raise HomeAssistantError(
                    "The configured Home Pi profile was not found."
                ) from err
            raise HomeAssistantError("Home Pi could not complete the AI task.") from err
        except (aiohttp.ClientError, TimeoutError, ValueError) as err:
            raise HomeAssistantError(
                "Home Pi could not confirm the AI task result."
            ) from err

        data: Any = text
        if task.structure is not None:
            try:
                data = json_loads(text)
                if not isinstance(data, dict):
                    raise ValueError("Expected a JSON object")
                data = task.structure(data)
            except (ValueError, probatio.Invalid) as err:
                raise HomeAssistantError(
                    "Home Pi returned data that did not match the requested structure."
                ) from err

        chat_log.async_add_assistant_content_without_tools(
            conversation.AssistantContent(agent_id=self.entity_id, content=text)
        )
        return ai_task.GenDataTaskResult(
            conversation_id=chat_log.conversation_id, data=data
        )

    async def _async_run_turn(self, prompt: str) -> str:
        """Use a fresh saved session and return only the final assistant reply."""
        async with self._client.ws_connect(f"{self._url}/api/sessions/ws") as ws:
            session = SessionSocket(ws, self._profile_id)
            created = await session.request("create")
            if not isinstance(created, dict) or not isinstance(
                session_id := created.get("sessionId"), str
            ):
                raise SessionError("Invalid Home Pi session")
            await session.request("attach", sessionId=session_id)
            async for _ in session.turn(session_id, prompt):
                pass
            # The stream can include assistant text from before a tool call.
            snapshot = await session.request("attach", sessionId=session_id)

        messages = snapshot.get("messages") if isinstance(snapshot, dict) else None
        if not isinstance(messages, list):
            raise SessionError("Invalid Home Pi session transcript")
        for message in reversed(messages):
            if not isinstance(message, dict) or message.get("role") != "assistant":
                continue
            blocks = message.get("content")
            if message.get("stopReason") != "stop" or not isinstance(blocks, list):
                break
            text = "".join(
                block["text"]
                for block in blocks
                if isinstance(block, dict)
                and block.get("type") == "text"
                and isinstance(block.get("text"), str)
            ).strip()
            if text:
                return text
            break
        raise SessionError("Home Pi did not return a final text reply")
