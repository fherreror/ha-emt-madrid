"""Waiting times and active incidents."""

from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import Runtime
from .coordinator import AlertsCoordinator, ArrivalsCoordinator
from .entity import service_device, stop_device

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry[Runtime],
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    entities: list[SensorEntity] = [Incidents(entry)]
    for stop, settings in entry.options.get("stops", {}).items():
        entities.extend(
            Arrival(entry, stop, settings["name"], line) for line in settings["lines"]
        )
    async_add_entities(entities)


class Arrival(CoordinatorEntity[ArrivalsCoordinator], SensorEntity):
    _attr_native_unit_of_measurement = UnitOfTime.MINUTES
    _attr_device_class = SensorDeviceClass.DURATION
    _attr_has_entity_name = True
    _attr_translation_key = "arrival"

    def __init__(
        self, entry: ConfigEntry[Runtime], stop: str, name: str, line: str
    ) -> None:
        super().__init__(entry.runtime_data.stops[stop])
        self.stop, self.line = stop, line
        self._attr_unique_id = f"{entry.entry_id}_stop_{stop}_{line}"
        self._attr_device_info = stop_device(entry.entry_id, stop, name)
        self._attr_translation_placeholders = {"line": line}

    @property
    def buses(self) -> list[dict[str, Any]]:
        return (self.coordinator.data or {}).get(self.line, [])

    def minutes(self, idx: int) -> int | None:
        if len(self.buses) <= idx:
            return None
        seconds = int(self.buses[idx]["estimateArrive"])
        if seconds == 999999:
            return 90 if self.line.startswith("N") else 45
        return max(0, seconds // 60)

    @property
    def native_value(self) -> int | None:
        return self.minutes(0)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        first = self.buses[0] if self.buses else {}
        return {
            "stop_id": self.stop,
            "line": self.line,
            "next_bus": self.minutes(1),
            "destination": first.get("destination"),
            "distance": first.get("DistanceBus"),
            "bus_id": first.get("bus"),
            "estimate_is_lower_bound": str(first.get("estimateArrive")) == "999999",
        }


class Incidents(CoordinatorEntity[AlertsCoordinator], SensorEntity):
    _attr_has_entity_name = True
    _attr_translation_key = "incidents"

    def __init__(self, entry: ConfigEntry[Runtime]) -> None:
        super().__init__(entry.runtime_data.alerts)
        self._attr_unique_id = f"{entry.entry_id}_incidents"
        self._attr_device_info = service_device(entry.entry_id)

    @property
    def native_value(self) -> int | None:
        return len(self.coordinator.data) if self.coordinator.data is not None else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"incidents": self.coordinator.data or []}
