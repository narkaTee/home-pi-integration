"""Verify that stale Tool Bridge tokens produce service-level Repairs."""

from datetime import timedelta
from unittest.mock import ANY, MagicMock, Mock, call

import pytest
from aiohttp import ClientConnectionError, ClientSession
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from homeassistant.util import dt as dt_util
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed

from custom_components.home_pi.bridge_health import BRIDGE_CHECK_INTERVAL
from custom_components.home_pi.connection import CONNECTION_PATH
from custom_components.home_pi.const import DOMAIN

from .conftest import SERVER_URL
from .pi_socket import SESSION_ID, PiSocket, response


def _probe(status: int = 204, *, protocol: str = "1", verified: bool = False) -> Mock:
    headers = {"X-Home-Pi-Session-Protocol": protocol}
    if verified:
        headers["X-Home-Pi-Assist-Bridge"] = "verified"
    return Mock(status=status, headers=headers)


def _issue(hass: HomeAssistant, entry: MockConfigEntry) -> ir.IssueEntry | None:
    return ir.async_get(hass).async_get_issue(
        DOMAIN, f"bridge_token_rejected_{entry.entry_id}"
    )


async def _load_with_token(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, "assist_bridge_token": "saved-test-token"}
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


async def _next_check(hass: HomeAssistant, count: int = 1) -> None:
    async_fire_time_changed(
        hass, dt_util.utcnow() + count * (BRIDGE_CHECK_INTERVAL + timedelta(seconds=1))
    )
    await hass.async_block_till_done()


async def test_reports_rotation_once_and_clears_after_verification(
    core: HomeAssistant, mock_service: MockConfigEntry, bridge_health_http: MagicMock
) -> None:
    """The periodic probe confirms rejection without unloading unrelated entities."""
    enter = bridge_health_http.get.return_value.__aenter__
    enter.side_effect = [
        _probe(),
        _probe(verified=True),
        _probe(),
        _probe(403),
        _probe(),
        _probe(403),
        _probe(),
        _probe(verified=True),
    ]
    await _load_with_token(core, mock_service)
    assert _issue(core, mock_service) is None
    assert bridge_health_http.get.call_args_list == [
        call(SERVER_URL + CONNECTION_PATH, timeout=ANY, allow_redirects=False),
        call(
            SERVER_URL + CONNECTION_PATH,
            headers={"Authorization": "Bearer saved-test-token"},
            timeout=ANY,
            allow_redirects=False,
        ),
    ]

    await _next_check(core)
    issue = _issue(core, mock_service)
    assert issue is not None
    assert issue.config_entry_id == mock_service.entry_id
    assert issue.severity is ir.IssueSeverity.WARNING
    assert issue.translation_key == "bridge_token_rejected"
    assert issue.translation_placeholders == {"service": mock_service.title}
    task = core.states.get("ai_task.home_pi_ai_task")
    assert task is not None and task.state != STATE_UNAVAILABLE

    await _next_check(core, 2)
    assert _issue(core, mock_service) is not None
    assert (
        sum(
            item.config_entry_id == mock_service.entry_id
            for item in ir.async_get(core).issues.values()
        )
        == 1
    )

    await _next_check(core, 3)
    assert _issue(core, mock_service) is None


@pytest.mark.parametrize(
    "probe",
    [ClientConnectionError(), _probe(503), _probe(protocol="2")],
)
async def test_other_failures_do_not_report_a_stale_token(
    core: HomeAssistant,
    mock_service: MockConfigEntry,
    bridge_health_http: MagicMock,
    probe: Exception | Mock,
) -> None:
    """An unreachable or incompatible server is not a token rejection."""
    bridge_health_http.get.return_value.__aenter__.side_effect = [probe]

    await _load_with_token(core, mock_service)

    assert _issue(core, mock_service) is None
    assert bridge_health_http.get.call_count == 1


async def test_removing_token_clears_repair_and_stops_checks(
    core: HomeAssistant, mock_service: MockConfigEntry, bridge_health_http: MagicMock
) -> None:
    """Only configured credentials are monitored."""
    bridge_health_http.get.return_value.__aenter__.side_effect = [_probe(), _probe(403)]
    await _load_with_token(core, mock_service)
    assert _issue(core, mock_service) is not None

    core.config_entries.async_update_entry(
        mock_service, data={**mock_service.data, "assist_bridge_token": ""}
    )
    await core.async_block_till_done()
    await _next_check(core)

    assert _issue(core, mock_service) is None
    assert bridge_health_http.get.call_count == 2


async def test_rejected_assist_turn_checks_immediately(
    core: HomeAssistant,
    mock_service: MockConfigEntry,
    bridge_health_http: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A denied turn confirms credential rejection without waiting for the timer."""
    bridge_health_http.get.return_value.__aenter__.side_effect = [
        _probe(),
        _probe(verified=True),
        _probe(),
        _probe(403),
    ]
    await _load_with_token(core, mock_service)
    assert _issue(core, mock_service) is None

    peer = PiSocket(
        response(1, {"sessionId": SESSION_ID}),
        response(2, {"messages": []}),
        response(3, error="FORBIDDEN"),
    )
    monkeypatch.setattr(ClientSession, "ws_connect", Mock(return_value=peer))
    await core.services.async_call(
        "conversation",
        "process",
        {
            "agent_id": "conversation.home_pi_conversation",
            "language": "en",
            "text": "Hi",
        },
        blocking=True,
        return_response=True,
    )
    await core.async_block_till_done()

    assert [command["op"] for command in peer.commands] == ["create", "attach", "turn"]
    assert bridge_health_http.get.call_count == 4
    assert _issue(core, mock_service) is not None
