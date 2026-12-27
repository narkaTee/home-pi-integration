"""Monitor the shared Tool Bridge credential for one Home Pi service."""

import asyncio
from datetime import datetime, timedelta

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_track_time_interval

from .connection import ConnectionCheckError, validate_connection
from .const import DOMAIN

BRIDGE_CHECK_INTERVAL = timedelta(minutes=5)
ISSUE_KEY = "bridge_token_rejected"


def _issue_id(entry: ConfigEntry) -> str:
    return f"{ISSUE_KEY}_{entry.entry_id}"


@callback
def async_clear_bridge_issue(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Clear the issue when the credential is valid or no longer configured."""
    ir.async_delete_issue(hass, DOMAIN, _issue_id(entry))


class BridgeHealth:
    """Check the service credential without blocking its entities."""

    def __init__(
        self, hass: HomeAssistant, entry: ConfigEntry, url: str, token: str
    ) -> None:
        self._hass = hass
        self._entry = entry
        self._url = url
        self._token = token
        self._client = async_get_clientsession(hass)
        self._task: asyncio.Task[None] | None = None

    @callback
    def async_start(self) -> None:
        """Check now and periodically until the config entry unloads."""
        self._entry.async_on_unload(
            async_track_time_interval(
                self._hass, self.async_request_check, BRIDGE_CHECK_INTERVAL
            )
        )
        self.async_request_check()

    @callback
    def async_request_check(self, _now: datetime | None = None) -> None:
        """Schedule one check, even if several agents request it."""
        if self._task is not None and not self._task.done():
            return
        self._task = self._entry.async_create_background_task(
            self._hass, self._async_check(), "Check Home Pi Tool Bridge token"
        )

    async def _async_check(self) -> None:
        rejected = False
        try:
            await validate_connection(self._client, self._url, self._token)
        except ConnectionCheckError as error:
            if error.code != "invalid_bridge_token":
                # An outage or incompatible endpoint is not evidence about the token.
                return
            rejected = True

        # Do not publish a result for credentials replaced while the check ran.
        if (
            self._entry.data.get("url") != self._url
            or self._entry.data.get("assist_bridge_token") != self._token
        ):
            return
        if not rejected:
            async_clear_bridge_issue(self._hass, self._entry)
            return
        ir.async_create_issue(
            self._hass,
            DOMAIN,
            _issue_id(self._entry),
            config_entry_id=self._entry.entry_id,
            is_fixable=False,
            is_persistent=True,
            severity=ir.IssueSeverity.WARNING,
            translation_key=ISSUE_KEY,
            translation_placeholders={"service": self._entry.title},
        )


type HomePiConfigEntry = ConfigEntry[BridgeHealth | None]
