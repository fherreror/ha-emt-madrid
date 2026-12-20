"""Waiting times and active incidents."""

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.const import UnitOfTime
from homeassistant.helpers.update_coordinator import CoordinatorEntity


async def async_setup_entry(hass, entry, async_add_entities):
    entities = [Incidents(entry)]
    for stop, settings in entry.options.get("stops", {}).items():
        entities.extend(
            Arrival(entry, stop, settings["name"], line) for line in settings["lines"]
        )
    async_add_entities(entities)


class Arrival(CoordinatorEntity, SensorEntity):
    _attr_native_unit_of_measurement = UnitOfTime.MINUTES
    _attr_device_class = SensorDeviceClass.DURATION
    _attr_icon = "mdi:bus-clock"

    def __init__(self, entry, stop, name, line):
        super().__init__(entry.runtime_data.stops[stop])
        self.stop, self.line = stop, line
        self._attr_unique_id = f"{entry.entry_id}_stop_{stop}_{line}"
        self._attr_name = f"Bus {line} · {name} ({stop})"

    @property
    def buses(self):
        return (self.coordinator.data or {}).get(self.line, [])

    def minutes(self, idx):
        if len(self.buses) <= idx:
            return None
        seconds = int(self.buses[idx]["estimateArrive"])
        if seconds == 999999:
            return 90 if self.line.startswith("N") else 45
        return max(0, seconds // 60)

    @property
    def native_value(self):
        return self.minutes(0)

    @property
    def extra_state_attributes(self):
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


class Incidents(CoordinatorEntity, SensorEntity):
    _attr_has_entity_name = True
    _attr_translation_key = "incidents"
    _attr_icon = "mdi:bus-alert"

    def __init__(self, entry):
        super().__init__(entry.runtime_data.alerts)
        self._attr_unique_id = f"{entry.entry_id}_incidents"

    @property
    def native_value(self):
        return len(self.coordinator.data) if self.coordinator.data is not None else None

    @property
    def extra_state_attributes(self):
        return {"incidents": self.coordinator.data or []}
