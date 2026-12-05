"""Home Pi conversation integration spike."""
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant

PLATFORMS = [Platform.CONVERSATION]


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up the conversation entity and remove the obsolete RPC token."""
    if "token" in entry.data:
        hass.config_entries.async_update_entry(entry, data={k: v for k, v in entry.data.items() if k != "token"})
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload the entity."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
