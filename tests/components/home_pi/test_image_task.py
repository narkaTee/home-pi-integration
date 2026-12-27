"""Exercise the native Generate image action and media storage."""

from base64 import b64decode
from collections.abc import Callable
from pathlib import Path
from unittest.mock import Mock

import pytest
from homeassistant.config_entries import SOURCE_USER
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util.json import JsonObjectType
from pytest_homeassistant.common import MockConfigEntry

from custom_components.home_pi.const import AI_TASK_IMAGE

from .pi_socket import PiSocket, response
from .test_ai_task import PNG

ENTITY_ID = "ai_task.home_pi_ai_task_image"


@pytest.mark.parametrize("reference", [False, True])
async def test_generate_image(
    core: HomeAssistant,
    mock_service: MockConfigEntry,
    tmp_path: Path,
    pi_websocket: Callable[[PiSocket], Mock],
    reference: bool,
) -> None:
    """Use a separate profile and return an image stored by Home Assistant."""
    hass = core
    hass.config.media_dirs.clear()
    hass.config.media_dirs["test"] = str(tmp_path)
    mock_service.add_to_hass(hass)
    assert await hass.config_entries.async_setup(mock_service.entry_id)
    flow = hass.config_entries.subentries
    form = await flow.async_init(
        (mock_service.entry_id, AI_TASK_IMAGE), context={"source": SOURCE_USER}
    )
    created = await flow.async_configure(
        form["flow_id"],
        {"name": "Home Pi AI Task Image", "profile_id": "ai-task-image"},
    )
    assert created.get("type") is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert hass.states.get(ENTITY_ID) is not None

    image = {"type": "image", "mimeType": "image/png", "data": PNG}
    peer = PiSocket(response(1, {"image": image, "model": "test-image-model"}))
    pi_websocket(peer)
    request: JsonObjectType = {
        "task_name": "Test picture",
        "entity_id": ENTITY_ID,
        "instructions": "Draw fruit",
    }
    expected: JsonObjectType = {
        "id": "1",
        "op": "generate_image",
        "profileId": "ai-task-image",
        "text": "Draw fruit",
    }
    if reference:
        image_path = tmp_path / "reference.png"
        await hass.async_add_executor_job(image_path.write_bytes, b64decode(PNG))
        request["attachments"] = [
            {
                "media_content_id": "media-source://media_source/test/reference.png",
                "media_content_type": "image/png",
            }
        ]
        expected["images"] = [{"mimeType": "image/png", "data": PNG}]

    result = await hass.services.async_call(
        "ai_task", "generate_image", request, blocking=True, return_response=True
    )
    assert peer.commands == [expected]
    assert result is not None
    assert result["mime_type"] == "image/png"
    assert result["model"] == "test-image-model"
    media_source_id = result.get("media_source_id")
    assert isinstance(media_source_id, str)
    assert media_source_id.startswith("media-source://ai_task/image/")
    assert result["url"]
    files = await hass.async_add_executor_job(
        lambda: list(tmp_path.glob("ai_task/image/*.png"))
    )
    assert len(files) == 1
    assert await hass.async_add_executor_job(files[0].read_bytes) == b64decode(PNG)

    pi_websocket(PiSocket(response(1, error="IMAGE_MODEL_UNAVAILABLE")))
    with pytest.raises(HomeAssistantError, match="image model is unavailable"):
        await hass.services.async_call(
            "ai_task", "generate_image", request, blocking=True, return_response=True
        )
