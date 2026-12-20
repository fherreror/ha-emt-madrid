"""Device information for the cloud service and its monitored stops."""

from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo

from .const import DOMAIN


def service_device(entry_id: str) -> DeviceInfo:
    return DeviceInfo(
        identifiers={(DOMAIN, entry_id)},
        entry_type=DeviceEntryType.SERVICE,
        manufacturer="EMT Madrid",
        name="EMT Madrid",
        configuration_url="https://mobilitylabs.emtmadrid.es/",
    )


def stop_device(entry_id: str, stop: str, name: str) -> DeviceInfo:
    return DeviceInfo(
        identifiers={(DOMAIN, f"{entry_id}_stop_{stop}")},
        entry_type=DeviceEntryType.SERVICE,
        manufacturer="EMT Madrid",
        name=f"{name} ({stop})",
        via_device=(DOMAIN, entry_id),
    )
