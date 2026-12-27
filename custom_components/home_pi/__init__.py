"""Home Pi integration."""

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant

from .bridge_health import BridgeHealth, HomePiConfigEntry, async_clear_bridge_issue
from .const import PI_ROAM

PLATFORMS = [Platform.CONVERSATION, Platform.AI_TASK]


def _platforms(entry: ConfigEntry) -> list[Platform]:
    if entry.data.get("backend") == PI_ROAM:
        return [Platform.CONVERSATION]
    return PLATFORMS


async def async_setup_entry(hass: HomeAssistant, entry: HomePiConfigEntry) -> bool:
    """Set up the entities configured under this service."""
    bridge_health = None
    if entry.data.get("backend") != PI_ROAM:
        url = entry.data.get("url")
        token = entry.data.get("assist_bridge_token")
        if url and token:
            bridge_health = BridgeHealth(hass, entry, url, token)
        elif not token:
            async_clear_bridge_issue(hass, entry)
    entry.runtime_data = bridge_health

    await hass.config_entries.async_forward_entry_setups(entry, _platforms(entry))
    entry.async_on_unload(entry.add_update_listener(_async_reload_entry))
    if bridge_health is not None:
        bridge_health.async_start()
    return True


async def _async_reload_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Apply changes to the service or its subentries."""
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload the service and its entities."""
    return await hass.config_entries.async_unload_platforms(entry, _platforms(entry))
