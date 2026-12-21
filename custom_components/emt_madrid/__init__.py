"""EMT Madrid integration."""

import asyncio
from dataclasses import dataclass

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.storage import Store

from .api import Client, EMTError, InvalidAuth
from .const import DOMAIN, PLATFORMS
from .coordinator import AlertsCoordinator, ArrivalsCoordinator


@dataclass
class Runtime:
    client: Client
    stops: dict[str, ArrivalsCoordinator]
    alerts: AlertsCoordinator


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry[Runtime]) -> bool:
    session = async_get_clientsession(hass)
    client = Client(session, entry.data["email"], entry.data["password"])
    try:
        await client.authenticate()
    except InvalidAuth as err:
        raise ConfigEntryAuthFailed(
            translation_domain=DOMAIN, translation_key="invalid_auth"
        ) from err
    except EMTError as err:
        raise ConfigEntryNotReady(
            translation_domain=DOMAIN, translation_key=err.translation_key
        ) from err
    settings = entry.options.get("stops", {})
    stops = {key: ArrivalsCoordinator(hass, entry, client, key) for key in settings}
    lines = {line for stop in settings.values() for line in stop["lines"]}
    alerts = AlertsCoordinator(hass, entry, session, lines)
    entry.runtime_data = Runtime(client, stops, alerts)
    registry = er.async_get(hass)
    prefix = f"{entry.entry_id}_stop_"
    wanted = {
        f"{prefix}{key}_{line}"
        for key, stop in settings.items()
        for line in stop["lines"]
    }
    for entity in er.async_entries_for_config_entry(registry, entry.entry_id):
        if entity.unique_id.startswith(prefix) and entity.unique_id not in wanted:
            registry.async_remove(entity.entity_id)
    devices = dr.async_get(hass)
    stop_ids = {(DOMAIN, f"{prefix}{stop}") for stop in settings}
    for device in dr.async_entries_for_config_entry(devices, entry.entry_id):
        if any(
            domain == DOMAIN and identifier.startswith(prefix)
            for domain, identifier in device.identifiers
        ) and not device.identifiers.intersection(stop_ids):
            devices.async_update_device(
                device.id, remove_config_entry_id=entry.entry_id
            )
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    if stop_ids:
        parent = devices.async_get_or_create(
            config_entry_id=entry.entry_id, identifiers={(DOMAIN, entry.entry_id)}
        )
        for device in dr.async_entries_for_config_entry(devices, entry.entry_id):
            if device.identifiers.intersection(stop_ids) and device.via_device_id != parent.id:
                devices.async_update_device(device.id, via_device_id=parent.id)
    await asyncio.gather(
        alerts.async_refresh(), *(coord.async_refresh() for coord in stops.values())
    )
    entry.async_on_unload(entry.add_update_listener(_reload))
    return True


async def _reload(hass: HomeAssistant, entry: ConfigEntry[Runtime]) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry[Runtime]) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry[Runtime]) -> None:
    await Store(hass, 1, f"{DOMAIN}.{entry.entry_id}.incidents").async_remove()
