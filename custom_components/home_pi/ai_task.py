"""Run Home Assistant AI tasks with a Pi profile."""

import asyncio
import json
from base64 import b64decode, b64encode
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

from .const import AI_TASK_DATA, AI_TASK_IMAGE
from .session import SessionError, SessionSocket, TurnImage

PARALLEL_UPDATES = 0

# Match the session socket's limits for image turns.
_MAX_IMAGE_BYTES = 10 * 1024 * 1024
# Allow the saved transcript to include base64 images and the model reply.
_MAX_SOCKET_MESSAGE_BYTES = 16 * 1024 * 1024
_MAX_IMAGES = 8
_IMAGE_MIME_TYPES = {"image/jpeg", "image/png", "image/gif", "image/webp"}


def _read_images(attachments: list[conversation.Attachment]) -> list[TurnImage]:
    """Read Home Assistant's resolved image files off the event loop."""
    if len(attachments) > _MAX_IMAGES:
        raise HomeAssistantError("Home Pi AI tasks accept up to eight images.")
    remaining = _MAX_IMAGE_BYTES
    images: list[TurnImage] = []
    for attachment in attachments:
        mime_type = attachment.mime_type.partition(";")[0].strip().lower()
        if mime_type not in _IMAGE_MIME_TYPES:
            raise HomeAssistantError(
                "Home Pi AI tasks accept only JPEG, PNG, GIF, and WebP attachments."
            )
        try:
            with attachment.path.open("rb") as file:
                data = file.read(remaining + 1)
        except OSError as err:
            raise HomeAssistantError("Home Pi could not read an attachment.") from err
        if not data:
            raise HomeAssistantError("Home Pi received an empty attachment.")
        remaining -= len(data)
        if remaining < 0:
            raise HomeAssistantError("Home Pi AI task images exceed 10 MiB in total.")
        images.append({"mimeType": mime_type, "data": b64encode(data).decode("ascii")})
    return images


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up one AI task entity per task subentry."""
    for kind, entity_class in (
        (AI_TASK_DATA, HomePiAITask),
        (AI_TASK_IMAGE, HomePiImageTask),
    ):
        for subentry in entry.get_subentries_of_type(kind):
            async_add_entities(
                [entity_class(hass, entry, subentry)],
                config_subentry_id=subentry.subentry_id,
            )


class HomePiTaskEntity(ai_task.AITaskEntity):
    """Use a profile and the shared service connection."""

    _attr_has_entity_name = True

    def __init__(
        self, hass: HomeAssistant, entry: ConfigEntry, subentry: ConfigSubentry
    ) -> None:
        self._profile_id = subentry.data["profile_id"]
        self._url = entry.data["url"]
        self._client = async_get_clientsession(hass)
        self._attr_unique_id = subentry.subentry_id
        self._attr_name = subentry.title

    async def _async_read_images(
        self, attachments: list[conversation.Attachment] | None
    ) -> list[TurnImage] | None:
        if attachments:
            return await self.hass.async_add_executor_job(_read_images, attachments)
        return None


class HomePiAITask(HomePiTaskEntity):
    """Generate text and structured data."""

    _attr_supported_features = (
        ai_task.AITaskEntityFeature.GENERATE_DATA
        | ai_task.AITaskEntityFeature.SUPPORT_ATTACHMENTS
    )

    async def _async_generate_data(
        self, task: ai_task.GenDataTask, chat_log: conversation.ChatLog
    ) -> ai_task.GenDataTaskResult:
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
                images = await self._async_read_images(task.attachments)
                text = await self._async_run_turn(prompt, images)
        except SessionError as err:
            if str(err) == "NOT_FOUND":
                raise HomeAssistantError(
                    "The configured Home Pi profile was not found."
                ) from err
            if str(err) == "IMAGE_INPUT_UNSUPPORTED":
                raise HomeAssistantError(
                    "The configured Home Pi profile's model does not support image input."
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

    async def _async_run_turn(self, prompt: str, images: list[TurnImage] | None) -> str:
        """Use a fresh saved session and return only the final assistant reply."""
        async with self._client.ws_connect(
            f"{self._url}/api/sessions/ws", max_msg_size=_MAX_SOCKET_MESSAGE_BYTES
        ) as ws:
            session = SessionSocket(ws, self._profile_id)
            session_id = await session.create_session()
            await session.request("attach", sessionId=session_id)
            async for _ in session.turn(session_id, prompt, images=images):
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


class HomePiImageTask(HomePiTaskEntity):
    """Generate images without a chat agent."""

    _attr_supported_features = (
        ai_task.AITaskEntityFeature.GENERATE_IMAGE
        | ai_task.AITaskEntityFeature.SUPPORT_ATTACHMENTS
    )

    async def _async_generate_image(
        self, task: ai_task.GenImageTask, chat_log: conversation.ChatLog
    ) -> ai_task.GenImageTaskResult:
        try:
            async with asyncio.timeout(150):
                images = await self._async_read_images(task.attachments)
                fields: dict[str, Any] = {"text": task.instructions}
                if images:
                    fields["images"] = images
                async with self._client.ws_connect(
                    f"{self._url}/api/sessions/ws",
                    max_msg_size=_MAX_SOCKET_MESSAGE_BYTES,
                ) as ws:
                    session = SessionSocket(ws, self._profile_id)
                    result = await session.request("generate_image", **fields)
        except SessionError as err:
            messages = {
                "NOT_FOUND": "The configured Home Pi profile was not found.",
                "IMAGE_MODEL_UNAVAILABLE": "The configured Home Pi image model is unavailable.",
                "IMAGE_INPUT_UNSUPPORTED": "The configured Home Pi model does not accept reference images.",
                "IMAGE_OUTPUT_TOO_LARGE": "The generated image exceeds Home Pi's size limit.",
            }
            raise HomeAssistantError(
                messages.get(str(err), "Home Pi could not generate an image.")
            ) from err
        except (aiohttp.ClientError, TimeoutError, ValueError) as err:
            raise HomeAssistantError(
                "Home Pi could not confirm the image result."
            ) from err

        image = result.get("image") if isinstance(result, dict) else None
        if (
            not isinstance(image, dict)
            or not isinstance(mime_type := image.get("mimeType"), str)
            or mime_type not in _IMAGE_MIME_TYPES
            or not isinstance(data := image.get("data"), str)
            or not isinstance(model := result.get("model"), str)
        ):
            raise HomeAssistantError("Home Pi returned an invalid image.")
        try:
            image_data = b64decode(data, validate=True)
        except ValueError as err:
            raise HomeAssistantError("Home Pi returned an invalid image.") from err
        if not image_data:
            raise HomeAssistantError("Home Pi returned an empty image.")
        return ai_task.GenImageTaskResult(
            image_data=image_data,
            conversation_id=chat_log.conversation_id,
            mime_type=mime_type,
            model=model,
        )
