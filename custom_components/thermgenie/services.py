"""Actions of ThermGenie, registered once with the integration and not with every thermostat."""

from typing import Any

import probatio as vol

from homeassistant.components.climate import DOMAIN as CLIMATE_DOMAIN
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.service import async_register_platform_entity_service

from .const import DOMAIN, ROUTINE_NAMES
from .feel import FEELINGS, REASONS

SERVICES: dict[str, tuple[dict[Any, Any] | None, str]] = {
    "reset_learning": (None, "async_reset_learning"),
    "set_routine": ({vol.Required("routine"): vol.In(ROUTINE_NAMES), vol.Required("enabled"): bool}, "async_set_routine"),
    "feel": ({vol.Required("feeling"): vol.In(FEELINGS)}, "async_feel_service"),
    "set_wellbeing": ({vol.Required("enabled"): bool}, "async_set_wellbeing"),
    "explain_feeling": (
        {vol.Required("reason"): vol.In((*REASONS, "normal")), vol.Optional("note"): cv.string},
        "async_explain_feeling",
    ),
}


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    """Register the actions, they exist even before the first thermostat is loaded."""
    for name, (schema, method) in SERVICES.items():
        async_register_platform_entity_service(hass, DOMAIN, name, entity_domain=CLIMATE_DOMAIN, schema=schema, func=method)
