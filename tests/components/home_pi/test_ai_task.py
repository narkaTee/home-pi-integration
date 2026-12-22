"""Test the native Generate data action against a scripted Pi peer."""

from collections.abc import Callable
from unittest.mock import Mock

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from .pi_socket import SESSION_ID, PiPeer, PiTurn

TEXT = "Write a short report"
STRUCTURE = {"report": {"required": True, "selector": {"text": {}}}}
ENTITY_ID = "ai_task.home_pi_ai_task"


@pytest.mark.usefixtures("home_pi")
@pytest.mark.parametrize(
    ("structure", "final_text", "expected"),
    [
        pytest.param({}, "Hello", "Hello", id="plain-text"),
        pytest.param(
            {"structure": STRUCTURE},
            '{"report":"Hello"}',
            {"report": "Hello"},
            id="structured",
        ),
    ],
)
async def test_generate_data(
    hass: HomeAssistant,
    pi_websocket: Callable[[PiPeer], Mock],
    structure: dict,
    final_text: str,
    expected: str | dict,
) -> None:
    """Complete a saved Pi turn, returning only the final assistant reply."""
    peer = PiPeer(PiTurn(final_text, intermediate_text="Checking a tool first"))
    connect = pi_websocket(peer)
    result = await hass.services.async_call(
        "ai_task",
        "generate_data",
        {
            "entity_id": ENTITY_ID,
            "task_name": "Test report",
            "instructions": TEXT,
            **structure,
        },
        blocking=True,
        return_response=True,
    )
    assert result is not None
    assert result["data"] == expected
    assert result["conversation_id"]
    connect.assert_called_once_with("http://home-pi.test:8099/api/sessions/ws")
    turn = next(command for command in peer.commands if command["op"] == "turn")
    assert turn["profileId"] == "ai-task"
    assert turn["sessionId"] == SESSION_ID
    assert "assist" not in turn
    assert turn["text"].startswith(TEXT)
    assert ("Return only a JSON object" in turn["text"]) == bool(structure)
    assert not peer.frames


@pytest.mark.usefixtures("home_pi")
@pytest.mark.parametrize(
    "final_text", ["not JSON", "{}"], ids=["bad-json", "missing-field"]
)
async def test_rejects_invalid_structured_data(
    hass: HomeAssistant,
    pi_websocket: Callable[[PiPeer], Mock],
    final_text: str,
) -> None:
    """Reject both invalid JSON and JSON that fails the Home Assistant schema."""
    pi_websocket(PiPeer(PiTurn(final_text)))
    with pytest.raises(
        HomeAssistantError, match="did not match the requested structure"
    ):
        await hass.services.async_call(
            "ai_task",
            "generate_data",
            {
                "entity_id": ENTITY_ID,
                "task_name": "Test report",
                "instructions": TEXT,
                "structure": STRUCTURE,
            },
            blocking=True,
            return_response=True,
        )
