"""Expose service notice changes in the Home Assistant UI."""

from typing import ClassVar

from homeassistant.components.event import EventEntity
from homeassistant.core import callback

from .const import INCIDENT_EVENT


async def async_setup_entry(hass, entry, async_add_entities):
    async_add_entities([IncidentEvent(entry.entry_id)])


class IncidentEvent(EventEntity):
    _attr_has_entity_name = True
    _attr_translation_key = "incident"
    _attr_event_types: ClassVar[list[str]] = ["new", "updated", "ended"]
    _attr_icon = "mdi:bus-alert"

    def __init__(self, entry_id):
        self.entry_id = entry_id
        self._attr_unique_id = f"{entry_id}_incident_event"

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        self.async_on_remove(self.hass.bus.async_listen(INCIDENT_EVENT, self.receive))

    @callback
    def receive(self, event):
        if event.data["entry_id"] == self.entry_id:
            self._trigger_event(event.data["change"], dict(event.data))
            self.async_write_ha_state()
