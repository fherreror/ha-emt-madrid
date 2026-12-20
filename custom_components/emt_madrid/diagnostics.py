"""Operational counters without credentials, selected locations or incident text."""

from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from . import Runtime


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ConfigEntry[Runtime]
) -> dict[str, Any]:
    runtime = entry.runtime_data
    return {
        "configured_stops": len(runtime.stops),
        "configured_stop_lines": sum(
            len(stop["lines"]) for stop in entry.options.get("stops", {}).values()
        ),
        "available_stops": sum(
            coord.last_update_success for coord in runtime.stops.values()
        ),
        "incident_feed_available": runtime.alerts.last_update_success,
    }
