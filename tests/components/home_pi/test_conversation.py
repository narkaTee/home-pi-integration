"""Test Assist conversations using Core and a scripted Pi peer."""

from collections.abc import Callable
from unittest.mock import Mock

import pytest
from homeassistant.components.homeassistant.exposed_entities import async_expose_entity
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component
from jmespath import search
from pytest_homeassistant.common import MockConfigEntry

from .pi_socket import SESSION_ID, PiPeer, PiTurn, ToolCall


@pytest.mark.usefixtures("home_pi")
async def test_conversation_reuses_the_saved_pi_session(
    hass: HomeAssistant,
    pi_websocket: Callable[[PiPeer], Mock],
) -> None:
    """A second HA turn opens a new socket but attaches to the same Pi session."""
    peer = PiPeer(PiTurn("Hello"), PiTurn("Still here"))
    connect = pi_websocket(peer)
    options = {"agent_id": "conversation.home_pi_conversation", "language": "en"}
    result = await hass.services.async_call(
        "conversation",
        "process",
        {**options, "text": "Hi"},
        blocking=True,
        return_response=True,
    )
    assert result is not None
    assert search("response.speech.plain.speech", result) == "Hello"
    chat_id = result["conversation_id"]
    second_start = len(peer.commands)
    result = await hass.services.async_call(
        "conversation",
        "process",
        {**options, "text": "Are you still there?", "conversation_id": chat_id},
        blocking=True,
        return_response=True,
    )
    assert result is not None
    assert result["conversation_id"] == chat_id
    assert search("response.speech.plain.speech", result) == "Still here"
    assert connect.call_count == 2
    second = peer.commands[second_start:]
    assert [command["op"] for command in second] == ["attach", "turn"]
    assert all(command["sessionId"] == SESSION_ID for command in second)
    assert "systemPrompt" not in second[-1]
    assert not peer.frames


async def test_conversation_executes_an_assist_tool(
    hass: HomeAssistant,
    home_pi: MockConfigEntry,
    pi_websocket: Callable[[PiPeer], Mock],
) -> None:
    """Use a real Assist tool to turn on a local helper and return its result to Pi."""
    helper_id = "input_boolean.test_switch"
    assert await async_setup_component(
        hass,
        "input_boolean",
        {"input_boolean": {"test_switch": {"name": "Test switch", "initial": False}}},
    )
    async_expose_entity(hass, "conversation", helper_id, True)
    hass.config_entries.async_update_entry(
        home_pi, data={**home_pi.data, "assist_bridge_token": "test-token"}
    )
    await hass.async_block_till_done()
    assert hass.states.is_state(helper_id, "off")

    tool = ToolCall("ha__intent__HassTurnOn", {"name": "Test switch"})
    peer = PiPeer(PiTurn("The switch is on", tool_call=tool), PiTurn("Yes"))
    connect = pi_websocket(peer)
    result = await hass.services.async_call(
        "conversation",
        "process",
        {
            "agent_id": "conversation.home_pi_conversation",
            "language": "en",
            "text": "Turn on the test switch",
        },
        blocking=True,
        return_response=True,
    )
    assert result is not None
    assert search("response.speech.plain.speech", result) == "The switch is on"
    assert hass.states.is_state(helper_id, "on")
    assert connect.call_args.kwargs["headers"] == {"Authorization": "Bearer test-token"}
    turn = next(command for command in peer.commands if command["op"] == "turn")
    assert tool.name in {offered["name"] for offered in turn["assist"]["tools"]}
    assert turn["text"] == "Turn on the test switch"
    assert turn["systemPrompt"].startswith(
        "You are a voice assistant for Home Assistant."
    )
    assert "names: Test switch" in turn["systemPrompt"]
    assert turn["systemPrompt"].endswith("Home Assistant tools have the ha__ prefix.")
    assert (
        "If the outcome is unknown, do not retry the action."
        not in turn["systemPrompt"]
    )
    tool_result = next(
        command for command in peer.commands if command["op"] == "tool_result"
    )
    assert tool_result["callId"] == tool.call_id
    assert tool_result["result"]["error"] is False

    follow_up = await hass.services.async_call(
        "conversation",
        "process",
        {
            "agent_id": "conversation.home_pi_conversation",
            "language": "en",
            "text": "Did that work?",
            "conversation_id": result["conversation_id"],
        },
        blocking=True,
        return_response=True,
    )
    assert follow_up is not None
    assert search("response.speech.plain.speech", follow_up) == "Yes"
    assert peer.commands[-1]["systemPrompt"] == turn["systemPrompt"]
