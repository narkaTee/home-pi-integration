"""Home Pi integration."""

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant

from .const import PI_ROAM

PLATFORMS = [Platform.CONVERSATION, Platform.AI_TASK]


def _platforms(entry: ConfigEntry) -> list[Platform]:
    if entry.data.get("backend") == PI_ROAM:
        return [Platform.CONVERSATION]
    return PLATFORMS


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up the entities configured under this service."""
    await hass.config_entries.async_forward_entry_setups(entry, _platforms(entry))
    entry.async_on_unload(entry.add_update_listener(_async_reload_entry))
    return True


async def _async_reload_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Apply changes to the service or its subentries."""
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload the service and its entities."""
    return await hass.config_entries.async_unload_platforms(entry, _platforms(entry))
