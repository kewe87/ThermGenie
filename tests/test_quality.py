"""Diagnostics and repair issues."""

from datetime import timedelta
import json

from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.json import JSONEncoder
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.thermgenie.const import DOMAIN
from custom_components.thermgenie.diagnostics import async_get_config_entry_diagnostics

from .test_climate import ENTITY, SENSOR, WZ, devices, radio, service, setup  # noqa: F401


async def test_diagnostics_keep_people_out(hass, radio):
    devices(hass)
    entry = await setup(hass, notify_service="notify.mobile_app_kevins_phone", presence_entity="person.kevin")
    data = await async_get_config_entry_diagnostics(hass, entry)
    json.dumps(data, cls=JSONEncoder)
    assert data["settings"]["notify_service"] == "**REDACTED**"
    assert data["settings"]["presence_entity"] == "**REDACTED**"
    assert data["settings"]["temperature_sensor"] == SENSOR
    assert data["state"] == hass.states.get(ENTITY).state
    assert WZ in data["devices"]
    assert data["faults"] == []
    assert "optimizer" in data["learned"]


async def test_silent_sensor_becomes_a_repair_issue_and_goes_again(hass, radio, freezer):
    devices(hass)
    entry = await setup(hass)
    await service(hass, "set_temperature", temperature=21.0, hvac_mode="heat")
    issues = ir.async_get(hass)
    key = (DOMAIN, f"{entry.entry_id}_sensor")
    for _ in range(2):
        freezer.tick(timedelta(minutes=130))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
    issue = issues.async_get_issue(*key)
    assert issue is not None
    assert issue.translation_key == "fault_sensor"
    assert issue.translation_placeholders == {"room": "Wohnbereich"}

    hass.states.async_set(SENSOR, "20.5")
    freezer.tick(timedelta(minutes=10))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert issues.async_get_issue(*key) is None


async def test_unavailable_device_names_it_and_unloading_clears(hass, radio, freezer):
    devices(hass)
    entry = await setup(hass)
    hass.states.async_set(WZ, "unavailable")
    freezer.tick(timedelta(hours=2))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    issues = ir.async_get(hass)
    issue = issues.async_get_issue(DOMAIN, f"{entry.entry_id}_device")
    assert issue is not None
    assert issue.translation_placeholders["devices"]
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert issues.async_get_issue(DOMAIN, f"{entry.entry_id}_device") is None


def test_the_history_keeps_out_diagnostics_and_doubled_values():
    # Each room wrote about 12 MB of attributes a week into the recorder: what changes with every
    # sensor report, the valve diagnostics and values with a sensor of their own stay out
    from custom_components.thermgenie.climate import ThermGenieClimate

    left_out = ThermGenieClimate._unrecorded_attributes
    for name in ("valve_control", "sensor_reported", "feel", "devices", "humidex", "dew_point", "comfort_temperature", "tendency"):
        assert name in left_out
    for name in ("profile", "regulated_target_temperature", "recovering", "heat_lock", "wellbeing"):
        assert name not in left_out  # how the room went stays in the history
