"""Test the lifecycle of the service and its entities."""

from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry


async def test_unload_marks_both_entities_unavailable(
    hass: HomeAssistant,
    home_pi: MockConfigEntry,
    entity_registry: er.EntityRegistry,
) -> None:
    """Unload both platforms while keeping their registry entries for the next load."""
    registered = er.async_entries_for_config_entry(entity_registry, home_pi.entry_id)
    entity_ids = [entity.entity_id for entity in registered]
    assert len(entity_ids) == 2
    assert all(hass.states.get(entity_id) is not None for entity_id in entity_ids)
    assert await hass.config_entries.async_unload(home_pi.entry_id)
    await hass.async_block_till_done()
    assert home_pi.state is ConfigEntryState.NOT_LOADED
    assert all(
        hass.states.is_state(entity_id, STATE_UNAVAILABLE) for entity_id in entity_ids
    )
    assert all(
        entity_registry.async_get(entity_id) is not None for entity_id in entity_ids
    )
