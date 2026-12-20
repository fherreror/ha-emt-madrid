"""Independent polling of arrivals and published incidents."""

import logging
from datetime import datetime, timedelta
from typing import Any
from xml.etree.ElementTree import ParseError

from aiohttp import ClientError, ClientSession
from defusedxml.common import DefusedXmlException
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .alerts import FEED, FollowedNotice, Snapshot, parse_feed, phase
from .api import MADRID, TIMEOUT, Client, EMTError, InvalidAuth
from .const import DOMAIN, INCIDENT_EVENT

_LOGGER = logging.getLogger(__name__)


type Arrivals = dict[str, list[dict[str, Any]]]


class ArrivalsCoordinator(DataUpdateCoordinator[Arrivals]):
    def __init__(
        self, hass: HomeAssistant, entry: ConfigEntry, client: Client, stop: str
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            name=f"EMT stop {stop}",
            config_entry=entry,
            update_interval=timedelta(minutes=1),
        )
        self.client = client
        self.stop = stop

    async def _async_update_data(self) -> Arrivals:
        try:
            return await self.client.arrivals(self.stop)
        except InvalidAuth as err:
            raise ConfigEntryAuthFailed(
                translation_domain=DOMAIN, translation_key="invalid_auth"
            ) from err
        except EMTError as err:
            raise UpdateFailed(
                translation_domain=DOMAIN, translation_key=err.translation_key
            ) from err


class AlertsCoordinator(DataUpdateCoordinator[list[FollowedNotice]]):
    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        session: ClientSession,
        lines: set[str],
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            name="EMT incidents",
            config_entry=entry,
            update_interval=timedelta(minutes=5),
        )
        self.session = session
        self.lines = set(lines)
        self.store = Store[Snapshot](hass, 1, f"{DOMAIN}.{entry.entry_id}.incidents")
        self.previous: Snapshot | None = None
        self.loaded = False
        self.entry_id = entry.entry_id

    async def _async_update_data(self) -> list[FollowedNotice]:
        if not self.lines:
            return []
        try:
            async with self.session.get(FEED, timeout=TIMEOUT) as response:
                response.raise_for_status()
                raw = await response.read()
            notices = await self.hass.async_add_executor_job(parse_feed, raw)
        except (
            ClientError,
            TimeoutError,
            ValueError,
            ParseError,
            DefusedXmlException,
        ) as err:
            raise UpdateFailed(
                translation_domain=DOMAIN, translation_key="feed_unavailable"
            ) from err
        if not self.loaded:
            self.previous = await self.store.async_load()
            self.loaded = True
        now = datetime.now(MADRID)
        current: dict[str, FollowedNotice] = {}
        for guid, notice in notices.items():
            watched = sorted(self.lines.intersection(notice["lines"]))
            status = phase(notice, now)
            if watched and status != "ended":
                current[guid] = {**notice, "monitored_lines": watched, "status": status}
        snapshot: Snapshot = {"lines": sorted(self.lines), "incidents": current}
        if snapshot != self.previous:
            old = self.previous
            await self.store.async_save(snapshot)
            self.previous = snapshot
            if old and set(old["lines"]) == self.lines:
                for guid, item in current.items():
                    if item != old["incidents"].get(guid):
                        self.emit(
                            "updated" if guid in old["incidents"] else "new", item
                        )
                for guid, item in old["incidents"].items():
                    if guid not in current:
                        self.emit("ended", {**item, "status": "ended"})
        return [item for item in current.values() if item["status"] == "active"]

    def emit(self, kind: str, incident: FollowedNotice) -> None:
        self.hass.bus.async_fire(
            INCIDENT_EVENT,
            {
                "entry_id": self.entry_id,
                "change": kind,
                **incident,
            },
        )
