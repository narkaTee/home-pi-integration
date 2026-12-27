"""Exercise the setup flows through Home Assistant's config entry manager."""

import json
from collections.abc import Callable
from unittest.mock import ANY, AsyncMock, MagicMock, Mock, call

import pytest
from aiohttp import ClientConnectionError, WSMessage, WSMsgType
from homeassistant.components import conversation
from homeassistant.config_entries import (
    SOURCE_RECONFIGURE,
    SOURCE_USER,
    ConfigEntryState,
    SubentryFlowContext,
    SubentryFlowResult,
)
from homeassistant.const import CONF_PROMPT
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType, UnknownHandler
from homeassistant.helpers import chat_session, llm
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.selector import BooleanSelector, TemplateSelector
from jmespath import search
from pytest_homeassistant.common import MockConfigEntry

from custom_components.home_pi.connection import CONNECTION_PATH
from custom_components.home_pi.const import (
    AI_TASK_DATA,
    AI_TASK_IMAGE,
    CONVERSATION,
    DOMAIN,
    PI_ROAM,
)

from .conftest import SERVER_URL
from .pi_socket import PiPeer, PiTurn


def _form_fields(result: SubentryFlowResult) -> dict:
    assert result.get("type") is FlowResultType.FORM
    schema = result.get("data_schema")
    assert schema is not None and isinstance(schema.schema, dict)
    return schema.schema


@pytest.fixture
def home_pi_http(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    """Mock only the HTTP client used by the setup flow."""
    session = MagicMock()
    monkeypatch.setattr(
        "custom_components.home_pi.config_flow.async_get_clientsession",
        lambda _hass: session,
    )
    return session


def _probe(
    status: int = 204,
    protocol: str | None = "1",
    verified: bool = False,
    **headers: str,
) -> Mock:
    if protocol is not None:
        headers["X-Home-Pi-Session-Protocol"] = protocol
    if verified:
        headers["X-Home-Pi-Assist-Bridge"] = "verified"
    return Mock(status=status, headers=headers)


def _get_probe(url, token=None):
    kwargs = {"headers": {"Authorization": f"Bearer {token}"}} if token else {}
    return call(url + CONNECTION_PATH, timeout=ANY, allow_redirects=False, **kwargs)


async def test_service_setup_recovers_and_rejects_duplicate(
    core: HomeAssistant,
    home_pi_http: MagicMock,
) -> None:
    """Correct a bad URL, then reject a second entry with the same server."""
    flow = core.config_entries.flow
    result = await flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result.get("last_step") is False
    result = await flow.async_configure(result["flow_id"], {"backend": "home_pi"})
    assert result.get("last_step") is True
    result = await flow.async_configure(
        result["flow_id"], {"url": "http://localhost:bad"}
    )
    assert result.get("type") is FlowResultType.FORM
    assert result.get("errors") == {"url": "invalid_url"}
    assert result.get("last_step") is True
    home_pi_http.get.assert_not_called()
    home_pi_http.get.return_value.__aenter__.side_effect = [
        _probe(),
        _probe(verified=True),
    ]

    result = await flow.async_configure(
        result["flow_id"],
        {"url": f" {SERVER_URL}/ ", "assist_bridge_token": " test-token "},
    )
    assert result.get("type") is FlowResultType.CREATE_ENTRY
    entry = result.get("result")
    assert entry is not None
    assert entry.state is ConfigEntryState.LOADED
    assert entry.data == {"url": SERVER_URL, "assist_bridge_token": "test-token"}
    assert set(entry.supported_subentry_types) == {
        CONVERSATION,
        AI_TASK_DATA,
        AI_TASK_IMAGE,
    }
    assert not entry.subentries

    duplicate = await flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    duplicate = await flow.async_configure(duplicate["flow_id"], {"backend": "home_pi"})
    duplicate = await flow.async_configure(duplicate["flow_id"], {"url": SERVER_URL})
    assert duplicate.get("type") is FlowResultType.ABORT
    assert duplicate.get("reason") == "already_configured"
    assert home_pi_http.get.call_args_list == [
        _get_probe(SERVER_URL),
        _get_probe(SERVER_URL, "test-token"),
    ]


@pytest.mark.parametrize(
    ("responses", "errors"),
    [
        ([ClientConnectionError()], {"base": "cannot_connect"}),
        ([TimeoutError()], {"base": "cannot_connect"}),
        ([_probe(503, None)], {"base": "cannot_connect"}),
        ([_probe(200, None)], {"base": "wrong_service"}),
        ([_probe(204, "2")], {"base": "wrong_service"}),
        (
            [_probe(302, None, Location="https://elsewhere.test/")],
            {"base": "wrong_service"},
        ),
        (
            [_probe(), _probe(302, "1", Location="https://elsewhere.test/")],
            {"base": "wrong_service"},
        ),
        ([_probe(), _probe(403)], {"assist_bridge_token": "invalid_bridge_token"}),
        ([_probe(), _probe()], {"assist_bridge_token": "invalid_bridge_token"}),
    ],
)
async def test_service_setup_rejects_failed_probe(
    core: HomeAssistant, home_pi_http: MagicMock, responses, errors
) -> None:
    """Reject connection errors and only send the token to an identified backend."""
    home_pi_http.get.return_value.__aenter__.side_effect = responses
    flow = core.config_entries.flow
    result = await flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    result = await flow.async_configure(result["flow_id"], {"backend": "home_pi"})
    result = await flow.async_configure(
        result["flow_id"], {"url": SERVER_URL, "assist_bridge_token": "not-echoed"}
    )
    assert result.get("type") is FlowResultType.FORM
    assert result.get("errors") == errors
    assert result.get("last_step") is True
    assert not core.config_entries.async_entries(DOMAIN)
    fields = result.get("data_schema")
    assert fields is not None
    assert "not-echoed" not in repr(fields)
    assert (
        home_pi_http.get.call_args_list
        == [
            _get_probe(SERVER_URL),
            _get_probe(SERVER_URL, "not-echoed"),
        ][: len(responses)]
    )


async def test_service_setup_without_bridge_token(
    core: HomeAssistant, home_pi_http: MagicMock
) -> None:
    """Allow text-only conversation without a token on a compatible backend."""
    home_pi_http.get.return_value.__aenter__.return_value = _probe()
    flow = core.config_entries.flow
    result = await flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    result = await flow.async_configure(result["flow_id"], {"backend": "home_pi"})
    result = await flow.async_configure(result["flow_id"], {"url": SERVER_URL})
    assert result.get("data") == {"url": SERVER_URL, "assist_bridge_token": ""}
    assert home_pi_http.get.call_args_list == [_get_probe(SERVER_URL)]


@pytest.mark.parametrize(
    ("changes", "token"),
    [
        ({}, "saved-token"),
        ({"assist_bridge_token": "  "}, "saved-token"),
        ({"assist_bridge_token": " replacement-token "}, "replacement-token"),
        ({"remove_bridge_token": True}, ""),
    ],
)
async def test_service_reconfigure_token(
    hass: HomeAssistant,
    home_pi: MockConfigEntry,
    home_pi_http: MagicMock,
    changes,
    token,
) -> None:
    """Keep, replace, or remove the saved token and preserve subentries."""
    hass.config_entries.async_update_entry(
        home_pi, data={**home_pi.data, "assist_bridge_token": "saved-token"}
    )
    await hass.async_block_till_done()
    subentries = dict(home_pi.subentries)
    home_pi_http.get.return_value.__aenter__.side_effect = [
        _probe(),
        *([_probe(verified=True)] if token else []),
    ]
    flow = hass.config_entries.flow
    result = await flow.async_init(
        DOMAIN, context={"source": SOURCE_RECONFIGURE, "entry_id": home_pi.entry_id}
    )
    schema = result.get("data_schema")
    assert schema is not None and isinstance(schema.schema, dict)
    assert isinstance(schema.schema["remove_bridge_token"], BooleanSelector)
    assert "saved-token" not in repr(schema)

    url = "https://new-home-pi.test"
    result = await flow.async_configure(result["flow_id"], {"url": url, **changes})
    assert result.get("reason") == "reconfigure_successful"
    await hass.async_block_till_done()
    assert home_pi.data == {"url": url, "assist_bridge_token": token}
    assert home_pi.title == "Home Pi (new-home-pi.test)"
    assert home_pi.state is ConfigEntryState.LOADED
    assert home_pi.subentries == subentries
    assert home_pi_http.get.call_args_list == [
        _get_probe(url),
        *([_get_probe(url, token)] if token else []),
    ]


async def test_failed_service_reconfiguration_does_not_save(
    hass: HomeAssistant, home_pi: MockConfigEntry, home_pi_http: MagicMock
) -> None:
    """Do not clear or replace existing settings after a failed check."""
    original = {**home_pi.data, "assist_bridge_token": "saved-token"}
    title = home_pi.title
    hass.config_entries.async_update_entry(home_pi, data=original)
    await hass.async_block_till_done()
    flow = hass.config_entries.flow
    result = await flow.async_init(
        DOMAIN, context={"source": SOURCE_RECONFIGURE, "entry_id": home_pi.entry_id}
    )
    url = "https://new-home-pi.test"
    result = await flow.async_configure(
        result["flow_id"],
        {
            "url": url,
            "remove_bridge_token": True,
            "assist_bridge_token": "replacement-token",
        },
    )
    assert result.get("errors") == {"assist_bridge_token": "conflicting_bridge_token"}
    home_pi_http.get.assert_not_called()

    home_pi_http.get.return_value.__aenter__.side_effect = [_probe(), _probe(403)]
    result = await flow.async_configure(
        result["flow_id"], {"url": url, "remove_bridge_token": False}
    )
    assert result.get("errors") == {"assist_bridge_token": "invalid_bridge_token"}
    assert home_pi_http.get.call_args_list == [
        _get_probe(url),
        _get_probe(url, "saved-token"),
    ]
    assert home_pi.data == original
    assert home_pi.title == title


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
    assert result.get("type") is FlowResultType.FORM
    assert result.get("errors") == {
        "name": "invalid_name",
        "profile_id": "invalid_profile",
    }
    result = await flow.async_configure(
        result["flow_id"], {"name": "Second task", "profile_id": "another-task"}
    )
    assert result.get("type") is FlowResultType.CREATE_ENTRY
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
    assert result.get("type") is FlowResultType.ABORT
    assert result.get("reason") == "reconfigure_successful"
    await hass.async_block_till_done()
    assert home_pi.subentries[subentry.subentry_id].data == {"profile_id": "ai-task"}
    assert (
        entity_registry.async_get_entity_id("ai_task", DOMAIN, subentry.subentry_id)
        == entity_id
    )
    assert hass.states.get(entity_id) is not None


async def test_conversation_instructions_can_be_edited_and_reset(
    hass: HomeAssistant,
    home_pi: MockConfigEntry,
    entity_registry: er.EntityRegistry,
    pi_websocket: Callable[[PiPeer], Mock],
) -> None:
    """Edit rendered instructions per agent and leave Assist context intact."""
    flow = hass.config_entries.subentries
    handler = (home_pi.entry_id, CONVERSATION)
    form = await flow.async_init(handler, context={"source": SOURCE_USER})
    assert CONF_PROMPT not in _form_fields(form)
    flow.async_abort(form["flow_id"])

    hass.config_entries.async_update_entry(
        home_pi, data={**home_pi.data, "assist_bridge_token": "test-token"}
    )
    await hass.async_block_till_done()
    form = await flow.async_init(handler, context={"source": SOURCE_USER})
    fields = _form_fields(form)
    assert isinstance(fields[CONF_PROMPT], TemplateSelector)
    key = next(key for key in fields if key.schema == CONF_PROMPT)
    assert key.description["suggested_value"] == llm.DEFAULT_INSTRUCTIONS_PROMPT

    settings = {"name": "Kitchen assistant", "profile_id": "conversation"}
    result = await flow.async_configure(
        form["flow_id"], {**settings, CONF_PROMPT: "Say hello to {{ ha_name }}."}
    )
    assert result.get("type") is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    subentry_id = next(
        entry.subentry_id
        for entry in home_pi.get_subentries_of_type(CONVERSATION)
        if entry.title == settings["name"]
    )
    entity_id = entity_registry.async_get_entity_id("conversation", DOMAIN, subentry_id)
    assert entity_id is not None
    assert (
        home_pi.subentries[subentry_id].data[CONF_PROMPT]
        == "Say hello to {{ ha_name }}."
    )
    context: SubentryFlowContext = {
        "source": SOURCE_RECONFIGURE,
        "subentry_id": subentry_id,
    }

    form = await flow.async_init(handler, context=context)
    key = next(key for key in _form_fields(form) if key.schema == CONF_PROMPT)
    assert key.description["suggested_value"] == "Say hello to {{ ha_name }}."
    result = await flow.async_configure(
        form["flow_id"], {**settings, CONF_PROMPT: "You serve {{ ha_name }}."}
    )
    assert result.get("reason") == "reconfigure_successful"
    await hass.async_block_till_done()

    def assert_prompt(peer: PiPeer, opening: str) -> None:
        turn = next(command for command in peer.commands if command["op"] == "turn")
        assert turn["systemPrompt"].startswith(opening)
        assert (
            "\n".join(turn["assist"]["prompt"].splitlines()[:-1])
            in turn["systemPrompt"]
        )

    async def conversation_turn() -> PiPeer:
        peer = PiPeer(PiTurn("OK"))
        pi_websocket(peer)
        reply = await hass.services.async_call(
            "conversation",
            "process",
            {"agent_id": entity_id, "text": "Hi", "language": "en"},
            blocking=True,
            return_response=True,
        )
        assert search("response.speech.plain.speech", reply) == "OK"
        return peer

    assert_prompt(
        await conversation_turn(), f"You serve {hass.config.location_name}.\n"
    )

    hass.config_entries.async_update_entry(home_pi, data={"url": SERVER_URL})
    await hass.async_block_till_done()
    form = await flow.async_init(handler, context=context)
    assert CONF_PROMPT not in _form_fields(form)
    await flow.async_configure(form["flow_id"], settings)
    assert (
        home_pi.subentries[subentry_id].data[CONF_PROMPT] == "You serve {{ ha_name }}."
    )
    await hass.async_block_till_done()

    hass.config_entries.async_update_entry(
        home_pi, data={**home_pi.data, "assist_bridge_token": "test-token"}
    )
    await hass.async_block_till_done()
    form = await flow.async_init(handler, context=context)
    result = await flow.async_configure(
        form["flow_id"], {**settings, CONF_PROMPT: "  "}
    )
    assert result.get("reason") == "reconfigure_successful"
    await hass.async_block_till_done()
    assert CONF_PROMPT not in home_pi.subentries[subentry_id].data
    assert_prompt(await conversation_turn(), llm.DEFAULT_INSTRUCTIONS_PROMPT)


async def test_roam_service_pairs_and_runs_a_text_conversation(
    core: HomeAssistant, monkeypatch
) -> None:
    """Send HA chat turns through a pairing, excluding tool results from history."""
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
    assert result.get("step_id") == "pi_roam"
    assert result.get("last_step") is True
    result = await flow.async_configure(result["flow_id"], {"url": url})
    entry = result.get("result")
    assert entry is not None
    assert entry.data == {"url": url, "backend": PI_ROAM}
    assert entry.state is ConfigEntryState.LOADED
    assert set(entry.supported_subentry_types) == {CONVERSATION}

    subflows = core.config_entries.subentries
    for kind in (AI_TASK_DATA, AI_TASK_IMAGE):
        with pytest.raises(UnknownHandler, match=f"does not support subentry '{kind}'"):
            await subflows.async_init(
                (entry.entry_id, kind), context={"source": SOURCE_USER}
            )
    session.post.assert_not_called()
    result = await subflows.async_init(
        (entry.entry_id, CONVERSATION), context={"source": SOURCE_USER}
    )
    assert result.get("step_id") == "pair_roam"
    assert result.get("last_step") is True
    result = await subflows.async_configure(
        result["flow_id"],
        {
            "name": "Kitchen",
            "invite": "https://elsewhere.test/_pi-roam/invite/#test.invite",
        },
    )
    assert result.get("errors") == {"invite": "invalid_invite"}
    session.post.assert_not_called()
    result = await subflows.async_configure(
        result["flow_id"],
        {"name": "Kitchen", "invite": f"{url}/_pi-roam/invite/#test.invite"},
    )
    assert result.get("type") is FlowResultType.CREATE_ENTRY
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
    assert search("response.speech.plain.speech", reply) == "Hello from Roam"
    assert reply is not None and isinstance(
        chat_id := reply.get("conversation_id"), str
    )
    with (
        chat_session.async_get_chat_session(core, chat_id, context=None) as active_chat,
        conversation.async_get_chat_log(core, active_chat) as chat_log,
    ):
        chat_log.content.append(
            conversation.ToolResultContent(
                agent_id=entity,
                tool_call_id="prior-tool-call",
                tool_name="GetDateTime",
                result=llm.ToolResult(data={"result": "tool output"}),
            )
        )
    second = await core.services.async_call(
        "conversation",
        "process",
        {**arguments, "text": "Remember?", "conversation_id": chat_id},
        blocking=True,
        return_response=True,
    )
    assert search("response.speech.plain.speech", second) == "I remember"
    assert session.ws_connect.call_args.args == (
        url + "/x/home-pi/profiles/local/target/conversation/ws",
    )
    assert session.ws_connect.call_args.kwargs["headers"] == {
        "Authorization": "Bearer signed.in"
    }
    request = socket.send_json.call_args.args[0]
    assert request["kind"] == "run"
    assert request["prompt"].endswith(
        "If the outcome is unknown, do not retry the action."
    )
    assert request["messages"] == [
        {"role": "user", "text": "Hi"},
        {"role": "assistant", "text": "Hello from Roam"},
        {"role": "user", "text": "Remember?"},
    ]
