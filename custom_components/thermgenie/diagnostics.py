"""Diagnostics: what a bug report needs, the settings, the state and what was learned."""

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .const import CONF_NOTIFY, CONF_PRESENCE

# Who lives there and whose phone gets the messages is nobody else's business
TO_REDACT = {CONF_NOTIFY, CONF_PRESENCE}


async def async_get_config_entry_diagnostics(hass: HomeAssistant, entry: ConfigEntry) -> dict[str, Any]:
    """Return the diagnostics of one thermostat."""
    runtime = entry.runtime_data
    climate = runtime.climate
    state = hass.states.get(climate.entity_id) if climate is not None and climate.entity_id else None
    return {
        "version": entry.version,
        "settings": async_redact_data({**entry.data, **entry.options}, TO_REDACT),
        "state": state.state if state else None,
        "attributes": dict(state.attributes) if state else None,
        "faults": climate.faults if climate is not None else None,
        "devices": {
            device.entity_id: dict(hass.states.get(device.entity_id).attributes) if hass.states.get(device.entity_id) else None
            for device in (climate.devices if climate is not None else [])
        },
        "learned": runtime.stored(),
    }
