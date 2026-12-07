"""Faults of a thermostat as repair issues, so they show under Settings and not only on the card."""

from typing import Any

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir

from .const import DOMAIN

# Faults that name a device are gathered into one issue per kind
NAMED = ("device", "command", "valve")


def issue_id(entry_id: str, kind: str) -> str:
    return f"{entry_id}_{kind}"


@callback
def async_sync_issues(hass: HomeAssistant, entry_id: str, room: str, faults: list[dict[str, Any]], shown: set[str]) -> set[str]:
    """Raise an issue for every kind of fault there is now and remove those that are gone. Returns the kinds shown."""
    devices: dict[str, list[str]] = {}
    for fault in faults:
        devices.setdefault(fault["kind"], [])
        if fault.get("device"):
            devices[fault["kind"]].append(fault["device"])
    for kind, names in devices.items():
        placeholders = {"room": room}
        if kind in NAMED:
            placeholders["devices"] = ", ".join(dict.fromkeys(names))
        ir.async_create_issue(
            hass,
            DOMAIN,
            issue_id(entry_id, kind),
            is_fixable=False,
            is_persistent=False,
            severity=ir.IssueSeverity.ERROR if kind == "internal" else ir.IssueSeverity.WARNING,
            translation_key=f"fault_{kind}",
            translation_placeholders=placeholders,
        )
    for kind in shown - devices.keys():
        ir.async_delete_issue(hass, DOMAIN, issue_id(entry_id, kind))
    return set(devices)


@callback
def async_clear_issues(hass: HomeAssistant, entry_id: str, shown: set[str]) -> None:
    """A thermostat that is unloaded or deleted leaves no issues behind."""
    for kind in shown:
        ir.async_delete_issue(hass, DOMAIN, issue_id(entry_id, kind))
