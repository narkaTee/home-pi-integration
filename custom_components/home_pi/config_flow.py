"""Configure a Home Pi service and the entities that use it."""

import re
from urllib.parse import urlsplit

import probatio
from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.helpers.selector import (
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .const import AI_TASK_DATA, AI_TASK_IMAGE, CONVERSATION, DOMAIN

DEFAULT_URL = "http://local-home-pi:8099"
PROFILE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")


def _valid_url(url: str) -> bool:
    try:
        parsed = urlsplit(url)
        port = parsed.port
        return (
            parsed.scheme in ("http", "https")
            and bool(parsed.hostname)
            and (port is None or port > 0)
            and parsed.username is None
            and parsed.password is None
            and not parsed.query
            and not parsed.fragment
        )
    except ValueError:
        return False


class HomePiConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Set up a shared connection to one Home Pi server."""

    VERSION = 2

    @classmethod
    @callback
    def async_get_supported_subentry_types(cls, config_entry):
        """Expose the add buttons on the service page."""
        return {
            CONVERSATION: HomePiConversationFlow,
            AI_TASK_DATA: HomePiAITaskFlow,
            AI_TASK_IMAGE: HomePiImageTaskFlow,
        }

    async def async_step_user(self, user_input=None):
        return self._configure("user", user_input)

    async def async_step_reconfigure(self, user_input=None):
        return self._configure("reconfigure", user_input, self._get_reconfigure_entry())

    def _configure(self, step_id, user_input, entry=None):
        errors = {}
        values = user_input if user_input is not None else (entry.data if entry else {})
        if user_input is not None:
            url = user_input["url"].strip().rstrip("/")
            if _valid_url(url):
                data = {
                    "url": url,
                    "assist_bridge_token": user_input.get(
                        "assist_bridge_token", ""
                    ).strip(),
                }
                title = f"Home Pi ({urlsplit(url).netloc})"
                if entry is not None:
                    if url != entry.data["url"]:
                        self._async_abort_entries_match({"url": url})
                    return self.async_update_and_abort(entry, title=title, data=data)
                self._async_abort_entries_match({"url": url})
                return self.async_create_entry(title=title, data=data)
            errors["url"] = "invalid_url"

        return self.async_show_form(
            step_id=step_id,
            errors=errors,
            data_schema=probatio.Schema(
                {
                    probatio.Required(
                        "url", default=values.get("url", DEFAULT_URL)
                    ): str,
                    probatio.Optional("assist_bridge_token"): TextSelector(
                        TextSelectorConfig(type=TextSelectorType.PASSWORD)
                    ),
                }
            ),
        )


class HomePiEntityFlow(config_entries.ConfigSubentryFlow):
    """Configure one entity and its profile under a service."""

    default_name: str
    default_profile: str

    async def async_step_user(self, user_input=None):
        return self._configure("user", user_input)

    async def async_step_reconfigure(self, user_input=None):
        return self._configure(
            "reconfigure", user_input, self._get_reconfigure_subentry()
        )

    def _configure(self, step_id, user_input, subentry=None):
        errors = {}
        name = subentry.title if subentry else self.default_name
        profile = subentry.data["profile_id"] if subentry else self.default_profile
        if user_input is not None:
            name = user_input["name"].strip()
            profile = user_input["profile_id"].strip()
            if not name:
                errors["name"] = "invalid_name"
            if not PROFILE_ID.fullmatch(profile):
                errors["profile_id"] = "invalid_profile"
            if not errors:
                data = {"profile_id": profile}
                if subentry is not None:
                    return self.async_update_and_abort(
                        self._get_entry(), subentry, title=name, data=data
                    )
                return self.async_create_entry(title=name, data=data)

        return self.async_show_form(
            step_id=step_id,
            errors=errors,
            data_schema=probatio.Schema(
                {
                    probatio.Required("name", default=name): str,
                    probatio.Required("profile_id", default=profile): str,
                }
            ),
        )


class HomePiConversationFlow(HomePiEntityFlow):
    """Add or change a conversation agent."""

    default_name = "Home Pi Conversation"
    default_profile = "conversation"


class HomePiAITaskFlow(HomePiEntityFlow):
    """Add or change an AI task entity."""

    default_name = "Home Pi AI Task"
    default_profile = "ai-task"


class HomePiImageTaskFlow(HomePiEntityFlow):
    """Add or change an image generation entity."""

    default_name = "Home Pi AI Task Image"
    default_profile = "ai-task-image"
