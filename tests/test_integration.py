from datetime import datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.emt_madrid.alerts import parse_feed, phase
from custom_components.emt_madrid.api import (
    MADRID,
    Client,
    EMTError,
    InvalidAuth,
)
from custom_components.emt_madrid.const import DOMAIN

DATA = {"email": "demo@example.org", "password": "example"}
ROOT = "custom_components.emt_madrid"
FEED = b"""<rss><channel><item><guid>a</guid><title>Works</title>
<description><![CDATA[Road closure<p><img src="logo"/></p>]]></description>
<link>https://example.org/a.pdf</link><category>27</category><category>19</category>
<rssAfectaDesde>20/12/2026 9:00:00</rssAfectaDesde>
<rssAfectaHasta>20/12/2026 12:00:00</rssAfectaHasta></item></channel></rss>"""


@pytest.mark.parametrize("code", ["00", "01", "0001"])
async def test_login(code):
    client = Client(None, **DATA)
    client.request = AsyncMock(
        return_value={"code": code, "data": [{"accessToken": "token"}]}
    )
    assert await client.authenticate() == await client.authenticate() == "token"
    assert client.request.await_count == 1


@pytest.mark.parametrize(
    ("response", "error"),
    [
        ({"code": "89"}, InvalidAuth),
        ({"code": "92"}, InvalidAuth),
        ({"code": "0001", "data": []}, EMTError),
        ({"code": "99"}, EMTError),
    ],
)
async def test_login_failures(response, error):
    client = Client(None, **DATA)
    client.request = AsyncMock(return_value=response)
    with pytest.raises(error) as exc:
        await client.authenticate()
    assert type(exc.value) is error


async def test_renew_and_sort():
    client = Client(None, **DATA)
    client.token = "expired"
    client.request = AsyncMock(
        side_effect=[
            {"code": "80"},
            {"code": "0001", "data": [{"accessToken": "new"}]},
            {
                "code": "00",
                "data": [
                    {
                        "Arrive": [
                            {"line": "27", "estimateArrive": 600},
                            {"line": "27", "estimateArrive": 90},
                        ]
                    }
                ],
            },
        ]
    )
    assert [b["estimateArrive"] for b in (await client.arrivals("72"))["27"]] == [
        90,
        600,
    ]
    assert client.token == "new"


async def test_night_arrivals():
    client = Client(None, **DATA)
    client.token = "valid"
    empty = {"code": "01", "data": [{"Arrive": []}]}
    night_bus = {"line": "N14", "estimateArrive": 1548}
    client.request = AsyncMock(
        side_effect=[
            empty,
            {"code": "00", "data": [{"Arrive": [night_bus, {**night_bus, "estimateArrive": 888888}]}]},
            empty,
            {"code": "01", "data": [{}]},
        ]
    )
    assert await client.arrivals("87") == {}
    assert await client.arrivals("1184") == {"N14": [night_bus]}
    with pytest.raises(EMTError):
        await client.catalog()
    with pytest.raises(EMTError):
        await client.arrivals("87")


def test_notice():
    notice = parse_feed(FEED)["a"]
    assert notice["description"] == "Road closure"
    assert notice["lines"] == ["19", "27"]
    assert notice["url"].endswith(".pdf")
    assert [
        phase(notice, datetime(2026, 12, 20, h, tzinfo=MADRID)) for h in (8, 10, 12)
    ] == ["scheduled", "active", "ended"]


async def test_setup_retry_and_reauth(hass):
    entry = MockConfigEntry(domain=DOMAIN, data=DATA)
    entry.add_to_hass(hass)
    with patch(f"{ROOT}.Client.authenticate", side_effect=EMTError("temporary")):
        await hass.config_entries.async_setup(entry.entry_id)
        assert entry.state is ConfigEntryState.SETUP_RETRY
    with patch(f"{ROOT}.Client.authenticate", side_effect=InvalidAuth("rejected")):
        await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
        assert any(
            flow["context"]["source"] == "reauth"
            for flow in hass.config_entries.flow.async_progress()
        )


async def test_account_and_stop_flow(hass):
    from custom_components.emt_madrid.coordinator import AlertsCoordinator

    with (
        patch.object(Client, "authenticate", return_value="token"),
        patch.object(
            Client,
            "catalog",
            return_value={
                "027": {"nameA": "Other", "nameB": "Plaza de Castilla", "label": "27"}
            },
        ),
        patch.object(Client, "stops", return_value={"72": "Test stop"}) as stops,
        patch.object(Client, "stop_lines", return_value=["19", "27", "45"]),
        patch.object(
            Client,
            "arrivals",
            return_value={"19": [{"estimateArrive": 120}, {"estimateArrive": 360}]},
        ) as arrivals,
        patch.object(AlertsCoordinator, "_async_update_data", return_value=[]),
    ):
        flow = hass.config_entries.flow
        r = await flow.async_init(DOMAIN, context={"source": "user"})
        r = await flow.async_configure(r["flow_id"], DATA)
        entry = r["result"]
        await hass.async_block_till_done()
        assert entry.state is ConfigEntryState.LOADED
        options = hass.config_entries.options
        r = await options.async_init(entry.entry_id)
        for data in (
            {"next_step_id": "add"},
            {"line": "027"},
            {"direction": "1"},
            {"stop": "72"},
            {"lines": ["19", "45"]},
        ):
            r = await options.async_configure(r["flow_id"], data)
        await hass.async_block_till_done()
        stops.assert_awaited_once_with("027", "1")
        arrivals.assert_awaited_once_with("72")
        assert entry.options["stops"]["72"]["lines"] == ["19", "45"]
        registry = er.async_get(hass)

        def entity(line):
            return registry.async_get_entity_id(
                "sensor", DOMAIN, f"{entry.entry_id}_stop_72_{line}"
            )

        assert entity("27") is None
        assert hass.states.get(entity("19")).state == "2"
        assert hass.states.get(entity("19")).attributes["next_bus"] == 6
        assert hass.states.get(entity("45")).state == "unknown"
        r = await options.async_init(entry.entry_id)
        for data in ({"next_step_id": "remove"}, {"stop": "72"}):
            r = await options.async_configure(r["flow_id"], data)
        await hass.async_block_till_done()
        assert entity("19") is None


async def test_incident_lifecycle(hass):
    from custom_components.emt_madrid.coordinator import AlertsCoordinator

    entry = MockConfigEntry(domain=DOMAIN, data=DATA)
    entry.add_to_hass(hass)
    session = MagicMock()
    response = session.get.return_value.__aenter__.return_value
    response.raise_for_status = MagicMock()
    response.read = AsyncMock()

    def coord():
        return AlertsCoordinator(hass, entry, session, ["19", "27"])

    c = coord()
    empty = b"<rss><channel/></rss>"
    current = FEED.replace(b"20/12/2026 9", b"20/12/2020 9").replace(
        b"20/12/2026 12", b"20/12/2099 12"
    )
    response.read.side_effect = [
        empty,
        current,
        current,
        b"invalid",
        current.replace(b"Works", b"Closure"),
        empty,
    ]
    changes = []
    hass.bus.async_listen("emt_madrid_incident", lambda e: changes.append(e.data))
    for obj in [c, c, (c := coord()), c, c, c]:
        await obj.async_refresh()
        await hass.async_block_till_done()
    assert [e["change"] for e in changes] == ["new", "updated", "ended"]
    assert changes[0]["monitored_lines"] == ["19", "27"]
    assert changes[0]["url"] == "https://example.org/a.pdf"


def transport(*replies):
    session = MagicMock()
    responses = []
    for status, body in replies:
        response = MagicMock(status=status)
        response.headers = {}
        response.json = AsyncMock(return_value=body)
        ctx = MagicMock()
        ctx.__aenter__.return_value = response
        responses.append(ctx)
    session.request.side_effect = responses
    return Client(session, **DATA)


async def test_catalogue_route_and_stop_contract():
    client = transport(
        (200, {"code": "0001", "data": [{"accessToken": "mock"}]}),
        (
            200,
            {
                "code": "00",
                "data": [{"line": "027", "label": "27", "nameA": "A", "nameB": "B"}],
            },
        ),
        (
            200,
            {
                "code": "00",
                "data": [
                    {
                        "line": "027",
                        "stops": [
                            {"stop": 72, "name": "First"},
                            {"stop": 4, "name": "Last"},
                        ],
                    }
                ],
            },
        ),
        (
            200,
            {
                "code": "00",
                "data": [
                    {
                        "stopId": 72,
                        "lines": [{"label": "27"}, {"label": "001"}, {"label": "27"}],
                    }
                ],
            },
        ),
    )
    assert (await client.catalog())["027"]["label"] == "27"
    assert list((await client.stops("027", "1")).items()) == [
        ("72", "First"),
        ("4", "Last"),
    ]
    assert await client.stop_lines("72") == ["27", "001"]
    assert client.session.request.call_count == 4


@pytest.mark.parametrize("reply", [(429, {}), (200, {"code": "98"})])
async def test_throttle_shared_session(reply):
    from custom_components.emt_madrid.api import QuotaExceeded

    client = transport(reply)
    for _ in range(2):
        with pytest.raises(QuotaExceeded):
            await client.authenticate()
    assert client.session.request.call_count == 1


@pytest.mark.parametrize(
    ("reply", "error"),
    [((401, {}), InvalidAuth), ((503, {}), EMTError), ((200, []), EMTError)],
)
async def test_http_errors(reply, error):
    with pytest.raises(error) as exc:
        await transport(reply).authenticate()
    assert type(exc.value) is error


async def test_repeated_token_rejection():
    client = transport(
        (401, {}), (200, {"code": "01", "data": [{"accessToken": "new"}]}), (401, {})
    )
    client.token = "old"
    with pytest.raises(EMTError, match="renewal failed"):
        await client.arrivals("72")
    assert client.token is None


@pytest.mark.parametrize(
    ("method", "args", "data"),
    [
        ("catalog", (), [{"label": "27"}]),
        ("stops", ("027", "1"), [{}]),
        ("stop_lines", ("72",), []),
        ("arrivals", ("72",), [{"Arrive": None}]),
        ("arrivals", ("72",), ["invalid"]),
        ("arrivals", ("72",), None),
    ],
)
async def test_malformed_data(method, args, data):
    client = transport((200, {"code": "00", "data": data}))
    client.token = "mock"
    with pytest.raises(EMTError):
        await getattr(client, method)(*args)


async def test_reauth_recovers_existing_entry(hass):
    entry = MockConfigEntry(domain=DOMAIN, data=DATA, unique_id=DATA["email"])
    entry.add_to_hass(hass)
    with patch.object(Client, "authenticate", side_effect=InvalidAuth("rejected")):
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        flow_id = hass.config_entries.flow.async_progress()[0]["flow_id"]
        result = await hass.config_entries.flow.async_configure(
            flow_id, {"password": "old"}
        )
        assert result["errors"] == {"base": "invalid_auth"}
    with patch.object(Client, "authenticate", return_value="new"):
        result = await hass.config_entries.flow.async_configure(
            flow_id, {"password": "changed"}
        )
        await hass.async_block_till_done()
        assert result["reason"] == "reauth_successful"
        assert entry.data["password"] == "changed"
        assert entry.state is ConfigEntryState.LOADED
        from custom_components.emt_madrid.diagnostics import (
            async_get_config_entry_diagnostics,
        )

        diagnostics = await async_get_config_entry_diagnostics(hass, entry)
        assert not set(diagnostics).intersection(DATA)
        assert diagnostics["configured_stops"] == 0


async def test_arrival_failure_does_not_remove_entities(hass):
    entry = MockConfigEntry(
        domain=DOMAIN,
        data=DATA,
        options={"stops": {"72": {"name": "Test", "lines": ["27"]}}},
    )
    entry.add_to_hass(hass)
    with (
        patch.object(Client, "authenticate", return_value="mock"),
        patch.object(
            Client,
            "arrivals",
            side_effect=[EMTError("temporary"), {"27": [{"estimateArrive": 999999}]}],
        ),
        patch(
            f"{ROOT}.coordinator.AlertsCoordinator._async_update_data", return_value=[]
        ),
    ):
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        entity = er.async_get(hass).async_get_entity_id(
            "sensor", DOMAIN, f"{entry.entry_id}_stop_72_27"
        )
        assert hass.states.get(entity).state == "unavailable"
        await entry.runtime_data.stops["72"].async_refresh()
        assert hass.states.get(entity).state == "45"
        assert hass.states.get(entity).attributes["estimate_is_lower_bound"]
        hass.bus.async_fire(
            "emt_madrid_incident",
            {"entry_id": entry.entry_id, "change": "new", "id": "a", "url": None},
        )
        await hass.async_block_till_done()
        entity = er.async_get(hass).async_get_entity_id(
            "event", DOMAIN, f"{entry.entry_id}_incident_event"
        )
        assert hass.states.get(entity).attributes["event_type"] == "new"


async def test_user_login_errors(hass):
    from custom_components.emt_madrid.api import QuotaExceeded

    flow = hass.config_entries.flow
    result = await flow.async_init(DOMAIN, context={"source": "user"})
    for error, key in [
        (QuotaExceeded("quota"), "quota"),
        (EMTError("temporary"), "cannot_connect"),
    ]:
        with patch.object(Client, "authenticate", side_effect=error):
            result = await flow.async_configure(result["flow_id"], DATA)
            assert result["errors"] == {"base": key}


@pytest.mark.parametrize("raw", [b"<html/>", b"<rss><channel><item/></channel></rss>"])
def test_invalid_feed_is_not_an_empty_snapshot(raw):
    with pytest.raises(ValueError):
        parse_feed(raw)


async def test_reconfigure_password_preserves_entry(hass):
    entry = MockConfigEntry(domain=DOMAIN, data=DATA, unique_id=DATA["email"])
    entry.add_to_hass(hass)
    with patch.object(Client, "authenticate", return_value="session"):
        await hass.config_entries.async_setup(entry.entry_id)
        flow = hass.config_entries.flow
        r = await flow.async_init(
            DOMAIN, context={"source": "reconfigure", "entry_id": entry.entry_id}
        )
        r = await flow.async_configure(r["flow_id"], {"password": "updated"})
        await hass.async_block_till_done()
        assert r["reason"] == "reconfigure_successful"
        assert entry.data == {**DATA, "password": "updated"}
        assert entry.state is ConfigEntryState.LOADED


async def test_options_retry_catalogue_stops_and_lines(hass):
    entry = MockConfigEntry(
        domain=DOMAIN,
        data=DATA,
        options={"stops": {"42": {"name": "Stop", "lines": ["27"]}}},
    )
    entry.add_to_hass(hass)
    from custom_components.emt_madrid.coordinator import AlertsCoordinator

    with (
        patch.object(Client, "authenticate", return_value="token"),
        patch.object(Client, "arrivals", return_value={}),
        patch.object(AlertsCoordinator, "_async_update_data", return_value=[]),
        patch.object(
            Client,
            "catalog",
            side_effect=[
                EMTError(),
                {},
                {"027": {"label": "27", "nameA": "A", "nameB": "B"}},
            ],
        ),
        patch.object(Client, "stops", side_effect=[EMTError(), {}, {"42": "Stop"}]),
        patch.object(
            Client,
            "stop_lines",
            side_effect=[EMTError(), [], ["27", "19"], ["27", "19"]],
        ),
    ):
        await hass.config_entries.async_setup(entry.entry_id)
        flow = hass.config_entries.options
        r = await flow.async_init(entry.entry_id)
        fid = r["flow_id"]
        for data, step, error in [
            ({"next_step_id": "add"}, "add", "cannot_connect"),
            ({}, "add", "no_results"),
            ({}, "add", None),
            ({"line": "027"}, "direction", None),
            ({"direction": "1"}, "direction", "cannot_connect"),
            ({"direction": "1"}, "direction", "no_results"),
            ({"direction": "1"}, "stop", None),
            ({"stop": "42"}, "stop", "cannot_connect"),
            ({"stop": "42"}, "stop", "no_results"),
            ({"stop": "42"}, "lines", None),
            ({"lines": []}, "lines", "select_lines"),
        ]:
            result = await flow.async_configure(fid, data)
            assert result["step_id"] == step
            assert (result.get("errors") or {}).get("base") == error
        await flow.async_configure(fid, {"lines": ["19"]})
        await hass.async_block_till_done()
        r = await flow.async_init(entry.entry_id)
        fid = r["flow_id"]
        await flow.async_configure(fid, {"next_step_id": "edit"})
        r = await flow.async_configure(fid, {"stop": "42"})
        assert r["step_id"] == "lines"
        await flow.async_configure(fid, {"lines": ["27", "19"]})
        await hass.async_block_till_done()
        assert entry.options["stops"]["42"]["lines"] == ["27", "19"]


async def test_existing_entity_survives_upgrade_and_device_is_removed(hass):
    from homeassistant.helpers import device_registry as dr

    from custom_components.emt_madrid.coordinator import AlertsCoordinator

    entry = MockConfigEntry(
        domain=DOMAIN,
        data=DATA,
        options={"stops": {"42": {"name": "Test", "lines": ["27"]}}},
    )
    entry.add_to_hass(hass)
    registry = er.async_get(hass)
    legacy = registry.async_get_or_create(
        "sensor",
        DOMAIN,
        f"{entry.entry_id}_stop_42_27",
        config_entry=entry,
        suggested_object_id="mi_autobus",
    )
    registry.async_update_entity(legacy.entity_id, name="Mi autobús")
    with (
        patch.object(Client, "authenticate", return_value="token"),
        patch.object(Client, "arrivals", return_value={}),
        patch.object(AlertsCoordinator, "_async_update_data", return_value=[]),
    ):
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        entity = registry.async_get(legacy.entity_id)
        assert entity.name == "Mi autobús" and entity.device_id
        device = dr.async_get(hass).async_get(entity.device_id)
        assert device.name == "Test (42)"
        parent = dr.async_get(hass).async_get(device.via_device_id)
        assert parent.identifiers == {(DOMAIN, entry.entry_id)}
        await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
        assert registry.async_get(legacy.entity_id).device_id == device.id
        assert dr.async_get(hass).async_get(device.id).via_device_id == parent.id
        hass.config_entries.async_update_entry(entry, options={"stops": {}})
        await hass.async_block_till_done()
        assert registry.async_get(legacy.entity_id) is None
        assert dr.async_get(hass).async_get(device.id) is None


def test_feed_rejects_doctype():
    with pytest.raises(ValueError, match="document type"):
        parse_feed(b"<!DOCTYPE rss><rss><channel/></rss>")
