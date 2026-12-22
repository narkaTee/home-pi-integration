"""Configure a Home Pi profile as an Assist agent."""

import re
from urllib.parse import urlsplit

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.helpers.selector import TextSelector, TextSelectorConfig, TextSelectorType


class HomePiConfigFlow(config_entries.ConfigFlow, domain="home_pi"):
    """Select an app and profile for this integration entry."""

    VERSION = 1

    async def async_step_user(self, user_input=None):
        return self._configure("user", user_input)

    async def async_step_reconfigure(self, user_input=None):
        return self._configure("reconfigure", user_input, self._get_reconfigure_entry())

    def _configure(self, step_id, user_input, entry=None):
        errors = {}
        values = user_input or (entry.data if entry else {})
        if user_input is not None:
            url = user_input["url"].strip().rstrip("/")
            profile = user_input["profile_id"].strip()
            try:
                parsed = urlsplit(url)
                valid_url = (
                    parsed.scheme in ("http", "https")
                    and parsed.hostname
                    and not (parsed.username or parsed.password or parsed.query or parsed.fragment)
                )
            except ValueError:
                valid_url = False
            if not valid_url:
                errors["url"] = "invalid_url"
            if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", profile):
                errors["profile_id"] = "invalid_profile"
            if not errors:
                data = {
                    "url": url,
                    "profile_id": profile,
                    "assist_bridge_token": user_input.get("assist_bridge_token", "").strip(),
                }
                if entry is not None:
                    return self.async_update_reload_and_abort(entry, data=data)
                return self.async_create_entry(title=f"Home Pi ({profile})", data=data)
        return self.async_show_form(
            step_id=step_id,
            errors=errors,
            data_schema=vol.Schema({
                vol.Required("url", default=values.get("url", "http://local-home-pi:8099")): str,
                vol.Required("profile_id", default=values.get("profile_id", "default")): str,
                vol.Optional("assist_bridge_token"): TextSelector(
                    TextSelectorConfig(type=TextSelectorType.PASSWORD)
                ),
            }),
        )
