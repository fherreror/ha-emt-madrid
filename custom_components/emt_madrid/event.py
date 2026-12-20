"""Expose service notice changes in the Home Assistant UI."""

from homeassistant.components.event import EventEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import Runtime
from .const import INCIDENT_EVENT
from .entity import service_device

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry[Runtime],
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities([IncidentEvent(entry.entry_id)])


class IncidentEvent(EventEntity):
    _attr_has_entity_name = True
    _attr_translation_key = "incident"

    def __init__(self, entry_id: str) -> None:
        self.entry_id = entry_id
        self._attr_event_types = ["new", "updated", "ended"]
        self._attr_device_info = service_device(entry_id)
        self._attr_unique_id = f"{entry_id}_incident_event"

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self.hass.bus.async_listen(INCIDENT_EVENT, self.receive))

    @callback
    def receive(self, event: Event) -> None:
        if event.data["entry_id"] == self.entry_id:
            self._trigger_event(event.data["change"], dict(event.data))
            self.async_write_ha_state()
