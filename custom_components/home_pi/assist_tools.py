"""Offer Home Assistant's Assist tools with their original execution context."""

import asyncio
import logging

import probatio
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import llm
from homeassistant.util.json import JsonObjectType

from .session_protocol import AssistToolOffer, AssistToolResult

_LOGGER = logging.getLogger(__name__)
_TOOL_PREFIX = "ha__"
ASSIST_TOOL_PREFIX_HINT = f"Home Assistant tools have the {_TOOL_PREFIX} prefix."


class AssistTools:
    """One Assist API instance for one conversation turn."""

    def __init__(self, api: llm.APIInstance) -> None:
        self.api = api
        self.tools = {f"{_TOOL_PREFIX}{tool.name}": tool for tool in api.tools}

    def offer(self) -> AssistToolOffer:
        return {
            # Keep the existing prompt for clients that use the legacy tool offer.
            "prompt": (
                f"{self.api.api_prompt}\n{ASSIST_TOOL_PREFIX_HINT} "
                "Only confirm actions after a successful tool result. "
                "If the outcome is unknown, do not retry the action."
            ),
            "tools": [
                {
                    "name": name,
                    "description": tool.description or tool.title or name,
                    "parameters": probatio.to_openapi(
                        tool.parameters,
                        custom_serializer=self.api.custom_serializer,
                        openapi_version="3.1.0",
                    ),
                }
                for name, tool in sorted(self.tools.items())
            ],
        }

    async def call(self, name: str, arguments: JsonObjectType) -> AssistToolResult:
        try:
            async with asyncio.timeout(15):
                result = await self.api.async_call_tool(
                    llm.ToolInput(tool_name=self.tools[name].name, tool_args=arguments)
                )
            return {
                "data": result.data,
                "error": result.error or result.data.get("response_type") == "error",
            }
        except (HomeAssistantError, probatio.Invalid) as err:
            return {"data": {"error": str(err)}, "error": True}
        except Exception:
            _LOGGER.exception("Home Assistant tool %s did not return a result", name)
            return {
                "data": {
                    "error": "Action outcome is unknown. Do not retry automatically."
                },
                "error": True,
            }
