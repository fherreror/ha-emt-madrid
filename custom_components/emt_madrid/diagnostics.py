"""Operational counters without credentials, selected locations or incident text."""


async def async_get_config_entry_diagnostics(hass, entry):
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
