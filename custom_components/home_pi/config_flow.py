"""Configure a Home Pi service and the entities that use it."""

import re
from urllib.parse import urlsplit

import probatio
from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .const import AI_TASK_DATA, AI_TASK_IMAGE, CONVERSATION, DOMAIN, PI_ROAM
from .roam import DEFAULT_URL as DEFAULT_ROAM_URL
from .roam import PairingError, pair_profile, valid_roam_url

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
        if user_input is not None:
            if user_input["backend"] == PI_ROAM:
                return await self.async_step_pi_roam()
            return await self.async_step_home_pi()
        return self.async_show_form(
            step_id="user",
            last_step=False,
            data_schema=probatio.Schema(
                {
                    probatio.Required("backend", default="home_pi"): SelectSelector(
                        SelectSelectorConfig(
                            options=[
                                {"value": "home_pi", "label": "Home Pi"},
                                {"value": PI_ROAM, "label": "Pi Roam"},
                            ],
                            mode=SelectSelectorMode.DROPDOWN,
                        )
                    )
                }
            ),
        )

    async def async_step_home_pi(self, user_input=None):
        return self._configure("home_pi", user_input)

    async def async_step_pi_roam(self, user_input=None):
        return self._configure_roam("pi_roam", user_input)

    async def async_step_reconfigure(self, user_input=None):
        entry = self._get_reconfigure_entry()
        if entry.data.get("backend") == PI_ROAM:
            if entry.subentries:
                return self.async_abort(reason="roam_profiles_paired")
            return self._configure_roam("reconfigure_roam", user_input, entry)
        return self._configure("reconfigure", user_input, entry)

    async def async_step_reconfigure_roam(self, user_input=None):
        return await self.async_step_reconfigure(user_input)

    def _configure_roam(self, step_id, user_input, entry=None):
        errors = {}
        url = entry.data["url"] if entry else DEFAULT_ROAM_URL
        if user_input is not None:
            url = user_input["url"].strip().rstrip("/")
            if valid_roam_url(url):
                if entry is None or url != entry.data["url"]:
                    self._async_abort_entries_match({"url": url})
                data = {"url": url, "backend": PI_ROAM}
                title = f"Pi Roam ({urlsplit(url).netloc})"
                if entry is not None:
                    return self.async_update_and_abort(entry, title=title, data=data)
                return self.async_create_entry(title=title, data=data)
            errors["url"] = "invalid_roam_url"
        return self.async_show_form(
            step_id=step_id,
            errors=errors,
            last_step=True,
            data_schema=probatio.Schema({probatio.Required("url", default=url): str}),
        )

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
            last_step=True,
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
    roam_kind: str

    async def async_step_user(self, user_input=None):
        if self._get_entry().data.get("backend") == PI_ROAM:
            return await self.async_step_pair_roam(user_input)
        return self._configure("user", user_input)

    async def async_step_pair_roam(self, user_input=None):
        errors = {}
        name = self.default_name
        if user_input is not None:
            name = user_input["name"].strip()
            if not name:
                errors["name"] = "invalid_name"
            else:
                url = self._get_entry().data["url"]
                try:
                    data = await pair_profile(
                        async_get_clientsession(self.hass),
                        url,
                        user_input["invite"].strip(),
                        name,
                        self.roam_kind,
                    )
                except PairingError as err:
                    errors["invite"] = str(err)
                else:
                    return self.async_create_entry(title=name, data=data)
        return self.async_show_form(
            step_id="pair_roam",
            errors=errors,
            last_step=True,
            data_schema=probatio.Schema(
                {
                    probatio.Required("name", default=name): str,
                    probatio.Required("invite"): TextSelector(
                        TextSelectorConfig(type=TextSelectorType.PASSWORD)
                    ),
                }
            ),
        )

    async def async_step_reconfigure(self, user_input=None):
        if self._get_entry().data.get("backend") == PI_ROAM:
            return self._rename_roam(user_input)
        return self._configure(
            "reconfigure", user_input, self._get_reconfigure_subentry()
        )

    async def async_step_rename_roam(self, user_input=None):
        return self._rename_roam(user_input)

    def _rename_roam(self, user_input):
        subentry = self._get_reconfigure_subentry()
        errors = {}
        if user_input is not None:
            name = user_input["name"].strip()
            if name:
                return self.async_update_and_abort(
                    self._get_entry(), subentry, title=name, data=dict(subentry.data)
                )
            errors["name"] = "invalid_name"
        return self.async_show_form(
            step_id="rename_roam",
            errors=errors,
            data_schema=probatio.Schema(
                {probatio.Required("name", default=subentry.title): str}
            ),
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
    roam_kind = "conversation"


class HomePiAITaskFlow(HomePiEntityFlow):
    """Add or change an AI task entity."""

    default_name = "Home Pi AI Task"
    default_profile = "ai-task"
    roam_kind = "data"


class HomePiImageTaskFlow(HomePiEntityFlow):
    """Add or change an image generation entity."""

    default_name = "Home Pi AI Task Image"
    default_profile = "ai-task-image"
    roam_kind = "image"
