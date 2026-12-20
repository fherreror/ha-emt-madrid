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
