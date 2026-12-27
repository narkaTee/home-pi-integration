"""Configure a Home Pi service and the entities that use it."""

import re
from urllib.parse import urlsplit

import probatio
from homeassistant import config_entries
from homeassistant.const import CONF_PROMPT
from homeassistant.core import callback
from homeassistant.helpers import llm
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    BooleanSelector,
    Selector,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TemplateSelector,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .bridge_health import async_clear_bridge_issue
from .connection import ConnectionCheckError, validate_connection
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
    def async_get_supported_subentry_types(
        cls, config_entry: config_entries.ConfigEntry
    ) -> dict[str, type[config_entries.ConfigSubentryFlow]]:
        """Expose the supported entity types for this service's backend."""
        if config_entry.data.get("backend") == PI_ROAM:
            return {CONVERSATION: HomePiConversationFlow}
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
        return await self._async_configure_home_pi("home_pi", user_input)

    async def async_step_pi_roam(self, user_input=None):
        return self._configure_roam("pi_roam", user_input)

    async def async_step_reconfigure(self, user_input=None):
        entry = self._get_reconfigure_entry()
        if entry.data.get("backend") == PI_ROAM:
            if entry.subentries:
                return self.async_abort(reason="roam_profiles_paired")
            return self._configure_roam("reconfigure_roam", user_input, entry)
        return await self._async_configure_home_pi("reconfigure", user_input, entry)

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

    async def _async_configure_home_pi(self, step_id, user_input, entry=None):
        errors = {}
        url = entry.data["url"] if entry is not None else DEFAULT_URL
        remove_token = False
        if user_input is not None:
            url = user_input["url"].strip().rstrip("/")
            new_token = user_input.get("assist_bridge_token", "").strip()
            remove_token = entry is not None and user_input.get(
                "remove_bridge_token", False
            )
            if not _valid_url(url):
                errors["url"] = "invalid_url"
            elif remove_token and new_token:
                errors["assist_bridge_token"] = "conflicting_bridge_token"
            else:
                check_duplicate = entry is None or url != entry.data["url"]
                if check_duplicate:
                    self._async_abort_entries_match({"url": url})
                saved_token = entry.data.get("assist_bridge_token", "") if entry else ""
                token = "" if remove_token else new_token or saved_token
                try:
                    await validate_connection(
                        async_get_clientsession(self.hass), url, token
                    )
                except ConnectionCheckError as err:
                    error = err.code
                    field = (
                        "assist_bridge_token"
                        if error == "invalid_bridge_token"
                        else "base"
                    )
                    errors[field] = error
                else:
                    if check_duplicate:
                        self._async_abort_entries_match({"url": url})
                    data = {"url": url, "assist_bridge_token": token}
                    title = f"Home Pi ({urlsplit(url).netloc})"
                    if entry is not None:
                        async_clear_bridge_issue(self.hass, entry)
                        return self.async_update_and_abort(
                            entry, title=title, data=data
                        )
                    return self.async_create_entry(title=title, data=data)

        fields: dict[probatio.Required | probatio.Optional, type[str] | Selector] = {
            probatio.Required("url", default=url): str,
            probatio.Optional("assist_bridge_token"): TextSelector(
                TextSelectorConfig(type=TextSelectorType.PASSWORD)
            ),
        }
        if entry is not None:
            fields[probatio.Optional("remove_bridge_token", default=remove_token)] = (
                BooleanSelector()
            )
        return self.async_show_form(
            step_id=step_id,
            errors=errors,
            last_step=True,
            data_schema=probatio.Schema(fields),
        )


class HomePiEntityFlow(config_entries.ConfigSubentryFlow):
    """Configure one entity and its profile under a service."""

    default_name: str
    default_profile: str
    roam_kind: str
    supports_system_prompt = False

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
        entry = self._get_entry()
        edit_system_prompt = self.supports_system_prompt and bool(
            entry.data.get("assist_bridge_token")
        )
        name = subentry.title if subentry else self.default_name
        profile = subentry.data["profile_id"] if subentry else self.default_profile
        system_prompt = subentry.data.get(CONF_PROMPT) if subentry else None
        if user_input is not None:
            name = user_input["name"].strip()
            profile = user_input["profile_id"].strip()
            if edit_system_prompt:
                system_prompt = user_input.get(CONF_PROMPT, "")
            if not name:
                errors["name"] = "invalid_name"
            if not PROFILE_ID.fullmatch(profile):
                errors["profile_id"] = "invalid_profile"
            if not errors:
                data = {"profile_id": profile}
                if system_prompt and system_prompt.strip() not in (
                    "",
                    llm.DEFAULT_INSTRUCTIONS_PROMPT.strip(),
                ):
                    data[CONF_PROMPT] = system_prompt
                if subentry is not None:
                    return self.async_update_and_abort(
                        entry, subentry, title=name, data=data
                    )
                return self.async_create_entry(title=name, data=data)

        fields: dict[probatio.Required | probatio.Optional, type[str] | Selector] = {
            probatio.Required("name", default=name): str,
            probatio.Required("profile_id", default=profile): str,
        }
        if edit_system_prompt:
            fields[
                probatio.Optional(
                    CONF_PROMPT,
                    description={
                        "suggested_value": system_prompt
                        if system_prompt is not None
                        else llm.DEFAULT_INSTRUCTIONS_PROMPT
                    },
                )
            ] = TemplateSelector()
        return self.async_show_form(
            step_id=step_id, errors=errors, data_schema=probatio.Schema(fields)
        )


class HomePiConversationFlow(HomePiEntityFlow):
    """Add or change a conversation agent."""

    default_name = "Home Pi Conversation"
    default_profile = "conversation"
    roam_kind = "conversation"
    supports_system_prompt = True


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
