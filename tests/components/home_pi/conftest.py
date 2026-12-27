"""Shared Home Assistant and Pi fixtures."""

from collections.abc import Callable
from unittest.mock import MagicMock, Mock

import pytest
from aiohttp import ClientSession
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component
from pytest_homeassistant.common import MockConfigEntry

from custom_components.home_pi.const import AI_TASK_DATA, CONVERSATION, DOMAIN

from .pi_socket import PiPeer

SERVER_URL = "http://home-pi.test:8099"


@pytest.fixture(autouse=True)
def bridge_health_http(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    """Keep background bridge health probes local to the test."""
    session = MagicMock()
    session.get.return_value.__aenter__.return_value = Mock(
        status=204,
        headers={
            "X-Home-Pi-Session-Protocol": "1",
            "X-Home-Pi-Assist-Bridge": "verified",
        },
    )
    monkeypatch.setattr(
        "custom_components.home_pi.bridge_health.async_get_clientsession",
        lambda _hass: session,
    )
    return session


@pytest.fixture
def mock_service() -> MockConfigEntry:
    """A service with one conversation and one data task entity."""
    return MockConfigEntry(
        domain=DOMAIN,
        version=2,
        data={"url": SERVER_URL},
        subentries_data=[
            {
                "subentry_type": kind,
                "title": name,
                "data": {"profile_id": profile},
                "unique_id": None,
            }
            for kind, name, profile in [
                (CONVERSATION, "Home Pi Conversation", "conversation"),
                (AI_TASK_DATA, "Home Pi AI Task", "ai-task"),
            ]
        ],
    )


@pytest.fixture
async def core(hass: HomeAssistant) -> HomeAssistant:
    """Load the base component that provides Assist's exposed entities."""
    assert await async_setup_component(hass, "homeassistant", {})
    return hass


@pytest.fixture
async def home_pi(
    core: HomeAssistant, mock_service: MockConfigEntry
) -> MockConfigEntry:
    """Load the real integration platforms and wait for entity registration."""
    mock_service.add_to_hass(core)
    assert await core.config_entries.async_setup(mock_service.entry_id)
    await core.async_block_till_done()
    return mock_service


@pytest.fixture
def pi_websocket(monkeypatch: pytest.MonkeyPatch) -> Callable[[PiPeer], Mock]:
    """Replace only the outbound HTTP client's WebSocket connection."""

    def configure(peer: PiPeer) -> Mock:
        connect = Mock(return_value=peer)
        monkeypatch.setattr(ClientSession, "ws_connect", connect)
        return connect

    return configure
