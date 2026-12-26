"""Exercise the setup flows through Home Assistant's config entry manager."""

import json
from unittest.mock import AsyncMock, MagicMock

from aiohttp import WSMessage, WSMsgType
from homeassistant.config_entries import (
    SOURCE_RECONFIGURE,
    SOURCE_USER,
    ConfigEntryState,
)
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.home_pi.const import AI_TASK_DATA, CONVERSATION, DOMAIN, PI_ROAM

from .conftest import SERVER_URL


async def test_service_setup_recovers_and_rejects_duplicate(
    core: HomeAssistant,
) -> None:
    """Correct a bad URL, then reject a second entry with the same server."""
    flow = core.config_entries.flow
    result = await flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["last_step"] is False
    result = await flow.async_configure(result["flow_id"], {"backend": "home_pi"})
    assert result["last_step"] is True
    result = await flow.async_configure(
        result["flow_id"], {"url": "http://localhost:bad"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"url": "invalid_url"}
    assert result["last_step"] is True

    result = await flow.async_configure(
        result["flow_id"],
        {"url": f" {SERVER_URL}/ ", "assist_bridge_token": " test-token "},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    entry = result["result"]
    assert entry.state is ConfigEntryState.LOADED
    assert entry.data == {"url": SERVER_URL, "assist_bridge_token": "test-token"}
    assert not entry.subentries

    duplicate = await flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    duplicate = await flow.async_configure(duplicate["flow_id"], {"backend": "home_pi"})
    duplicate = await flow.async_configure(duplicate["flow_id"], {"url": SERVER_URL})
    assert duplicate["type"] is FlowResultType.ABORT
    assert duplicate["reason"] == "already_configured"


async def test_subentry_setup_and_reconfiguration(
    hass: HomeAssistant,
    home_pi: MockConfigEntry,
    entity_registry: er.EntityRegistry,
) -> None:
    """Add a second task and reconfigure it without replacing the entity."""
    flow = hass.config_entries.subentries
    handler = (home_pi.entry_id, AI_TASK_DATA)
    result = await flow.async_init(handler, context={"source": SOURCE_USER})
    result = await flow.async_configure(
        result["flow_id"], {"name": " ", "profile_id": "../bad"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"name": "invalid_name", "profile_id": "invalid_profile"}
    result = await flow.async_configure(
        result["flow_id"], {"name": "Second task", "profile_id": "another-task"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()

    subentry = next(
        entry
        for entry in home_pi.get_subentries_of_type(AI_TASK_DATA)
        if entry.title == "Second task"
    )
    entity_id = entity_registry.async_get_entity_id(
        "ai_task", DOMAIN, subentry.subentry_id
    )
    assert entity_id is not None
    assert hass.states.get(entity_id) is not None
    registered = er.async_entries_for_config_entry(entity_registry, home_pi.entry_id)
    assert len(registered) == 3
    assert {entity.config_subentry_id for entity in registered} == set(
        home_pi.subentries
    )
    assert len(home_pi.get_subentries_of_type(CONVERSATION)) == 1

    result = await flow.async_init(
        handler,
        context={"source": SOURCE_RECONFIGURE, "subentry_id": subentry.subentry_id},
    )
    result = await flow.async_configure(
        result["flow_id"], {"name": "Renamed task", "profile_id": "ai-task"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    await hass.async_block_till_done()
    assert home_pi.subentries[subentry.subentry_id].data == {"profile_id": "ai-task"}
    assert (
        entity_registry.async_get_entity_id("ai_task", DOMAIN, subentry.subentry_id)
        == entity_id
    )
    assert hass.states.get(entity_id) is not None


async def test_roam_service_pairs_and_runs_a_text_conversation(
    core, monkeypatch
) -> None:
    """Use a profile-scoped token to carry HA chat turns without tools."""
    url = "http://127.0.0.1:18799"
    session = MagicMock()
    redeemed = session.post.return_value.__aenter__.return_value
    redeemed.status = 200
    redeemed.json = AsyncMock(
        return_value={"open": "/w/root/local/t/target", "token": "signed.in"}
    )
    descriptor = session.get.return_value.__aenter__.return_value
    descriptor.status = 200
    descriptor.json = AsyncMock(
        return_value={"name": "Kitchen", "kind": "conversation"}
    )
    monkeypatch.setattr(
        "custom_components.home_pi.config_flow.async_get_clientsession",
        lambda _hass: session,
    )
    flow = core.config_entries.flow
    result = await flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    result = await flow.async_configure(result["flow_id"], {"backend": PI_ROAM})
    assert result["step_id"] == "pi_roam"
    assert result["last_step"] is True
    result = await flow.async_configure(result["flow_id"], {"url": url})
    entry = result["result"]
    assert entry.data == {"url": url, "backend": PI_ROAM}
    assert entry.state is ConfigEntryState.LOADED

    subflows = core.config_entries.subentries
    result = await subflows.async_init(
        (entry.entry_id, CONVERSATION), context={"source": SOURCE_USER}
    )
    assert result["step_id"] == "pair_roam"
    assert result["last_step"] is True
    result = await subflows.async_configure(
        result["flow_id"],
        {
            "name": "Kitchen",
            "invite": "https://elsewhere.test/_pi-roam/invite/#test.invite",
        },
    )
    assert result["errors"] == {"invite": "invalid_invite"}
    session.post.assert_not_called()
    result = await subflows.async_configure(
        result["flow_id"],
        {"name": "Kitchen", "invite": f"{url}/_pi-roam/invite/#test.invite"},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert session.post.call_args.args == (url + "/_pi-roam/invite/",)
    assert session.post.call_args.kwargs["json"] == {
        "token": "test.invite",
        "name": "Home Assistant: Kitchen",
    }
    assert session.get.call_args.args == (url + "/x/home-pi/profiles/local/target",)
    assert session.get.call_args.kwargs["headers"] == {
        "Authorization": "Bearer signed.in"
    }
    assert session.get.call_args.kwargs["allow_redirects"] is False
    paired = next(iter(entry.subentries.values()))
    assert paired.data == {
        "workspace_id": "local",
        "profile_id": "target",
        "roam_token": "signed.in",
    }
    await core.async_block_till_done()
    entity = er.async_get(core).async_get_entity_id(
        "conversation", DOMAIN, paired.subentry_id
    )
    assert entity is not None
    assert core.states.get(entity) is not None

    socket = session.ws_connect.return_value.__aenter__.return_value
    socket.send_json = AsyncMock()
    socket.receive = AsyncMock(
        side_effect=[
            WSMessage(
                WSMsgType.TEXT,
                json.dumps({"kind": "reply", "text": "Hello from Roam"}),
                None,
            ),
            WSMessage(
                WSMsgType.TEXT,
                json.dumps({"kind": "reply", "text": "I remember"}),
                None,
            ),
        ]
    )
    session.__aenter__.return_value = session
    monkeypatch.setattr(
        "custom_components.home_pi.roam_conversation.async_create_clientsession",
        lambda _hass, **_kwargs: session,
    )
    await core.config_entries.async_reload(entry.entry_id)
    await core.async_block_till_done()
    arguments = {"agent_id": entity, "language": "en"}
    reply = await core.services.async_call(
        "conversation",
        "process",
        {**arguments, "text": "Hi"},
        blocking=True,
        return_response=True,
    )
    assert reply["response"]["speech"]["plain"]["speech"] == "Hello from Roam"
    second = await core.services.async_call(
        "conversation",
        "process",
        {**arguments, "text": "Remember?", "conversation_id": reply["conversation_id"]},
        blocking=True,
        return_response=True,
    )
    assert second["response"]["speech"]["plain"]["speech"] == "I remember"
    assert session.ws_connect.call_args.args == (
        url + "/x/home-pi/profiles/local/target/conversation/ws",
    )
    assert session.ws_connect.call_args.kwargs["headers"] == {
        "Authorization": "Bearer signed.in"
    }
    request = socket.send_json.call_args.args[0]
    assert request["kind"] == "run"
    assert request["messages"] == [
        {"role": "user", "text": "Hi"},
        {"role": "assistant", "text": "Hello from Roam"},
        {"role": "user", "text": "Remember?"},
    ]
