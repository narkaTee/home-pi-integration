"""Exercise the setup flows through Home Assistant's config entry manager."""

from homeassistant.config_entries import (
    SOURCE_RECONFIGURE,
    SOURCE_USER,
    ConfigEntryState,
)
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.home_pi.const import AI_TASK_DATA, CONVERSATION, DOMAIN

from .conftest import SERVER_URL


async def test_service_setup_recovers_and_rejects_duplicate(
    core: HomeAssistant,
) -> None:
    """Correct a bad URL, then reject a second entry with the same server."""
    flow = core.config_entries.flow
    result = await flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    result = await flow.async_configure(
        result["flow_id"], {"url": "http://localhost:bad"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"url": "invalid_url"}

    result = await flow.async_configure(
        result["flow_id"],
        {"url": f" {SERVER_URL}/ ", "assist_bridge_token": " test-token "},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    entry = result["result"]
    assert entry.state is ConfigEntryState.LOADED
    assert entry.data == {"url": SERVER_URL, "assist_bridge_token": "test-token"}
    assert not entry.subentries

    duplicate = await flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    duplicate = await flow.async_configure(duplicate["flow_id"], {"url": SERVER_URL})
    assert duplicate["type"] is FlowResultType.ABORT
    assert duplicate["reason"] == "already_configured"


async def test_subentry_setup_and_reconfiguration(
    hass: HomeAssistant,
    home_pi: MockConfigEntry,
    entity_registry: er.EntityRegistry,
) -> None:
    """Add a second task and reconfigure it without replacing the entity."""
    flow = hass.config_entries.subentries
    handler = (home_pi.entry_id, AI_TASK_DATA)
    result = await flow.async_init(handler, context={"source": SOURCE_USER})
    result = await flow.async_configure(
        result["flow_id"], {"name": " ", "profile_id": "../bad"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"name": "invalid_name", "profile_id": "invalid_profile"}
    result = await flow.async_configure(
        result["flow_id"], {"name": "Second task", "profile_id": "another-task"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()

    subentry = next(
        entry
        for entry in home_pi.get_subentries_of_type(AI_TASK_DATA)
        if entry.title == "Second task"
    )
    entity_id = entity_registry.async_get_entity_id(
        "ai_task", DOMAIN, subentry.subentry_id
    )
    assert entity_id is not None
    assert hass.states.get(entity_id) is not None
    registered = er.async_entries_for_config_entry(entity_registry, home_pi.entry_id)
    assert len(registered) == 3
    assert {entity.config_subentry_id for entity in registered} == set(
        home_pi.subentries
    )
    assert len(home_pi.get_subentries_of_type(CONVERSATION)) == 1

    result = await flow.async_init(
        handler,
        context={"source": SOURCE_RECONFIGURE, "subentry_id": subentry.subentry_id},
    )
    result = await flow.async_configure(
        result["flow_id"], {"name": "Renamed task", "profile_id": "ai-task"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    await hass.async_block_till_done()
    assert home_pi.subentries[subentry.subentry_id].data == {"profile_id": "ai-task"}
    assert (
        entity_registry.async_get_entity_id("ai_task", DOMAIN, subentry.subentry_id)
        == entity_id
    )
    assert hass.states.get(entity_id) is not None
