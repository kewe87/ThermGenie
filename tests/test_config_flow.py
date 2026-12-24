"""Every branch of the setup wizard and the settings that the climate tests do not walk through."""

from unittest.mock import patch

from homeassistant.config_entries import SOURCE_USER
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr, entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.thermgenie.const import DOMAIN

from .test_climate import AC, ENTITY, KU, SENSOR, WZ, _ai_flow, _page, devices, radio, setup  # noqa: F401


async def _user(hass, **fields):
    flow = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    return flow, await hass.config_entries.flow.async_configure(flow["flow_id"], {"name": "Wohnbereich", "temperature_sensor": SENSOR, **fields})


async def test_cooler_cannot_also_be_a_heater(hass, radio):
    devices(hass)
    _flow, page = await _user(hass, heaters=[WZ, AC], cooler=AC)
    assert page["errors"] == {"base": "cooler_is_heater"}


async def test_at_most_six_heaters(hass, radio):
    devices(hass)
    heaters = [f"climate.h{i}" for i in range(7)]
    _flow, page = await _user(hass, heaters=heaters)
    assert page["errors"] == {"base": "too_many_heaters"}


async def test_same_name_cannot_be_set_up_twice(hass, radio):
    devices(hass)
    MockConfigEntry(domain=DOMAIN, title="Wohnbereich", unique_id="wohnbereich", data={}).add_to_hass(hass)
    _flow, page = await _user(hass, heaters=[WZ])
    assert page["type"] is FlowResultType.ABORT
    assert page["reason"] == "already_configured"


async def test_air_page_checks_its_limits_and_saves(hass, radio):
    devices(hass)
    entry = await setup(hass)
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    page = await _page(hass, flow, "air")
    assert page["step_id"] == "air"
    bad = await hass.config_entries.options.async_configure(flow["flow_id"], {"air_fan": "fan.wz", "air_difference_on": 1.0, "air_difference_off": 1.0})
    assert bad["errors"] == {"base": "air_limits"}
    page = await hass.config_entries.options.async_configure(flow["flow_id"], {"air_fan": "fan.wz", "air_difference_on": 2.0, "air_difference_off": 0.5})
    assert page["type"] is FlowResultType.MENU
    done = await _page(hass, flow, "save")
    assert done["data"]["air_fan"] == "fan.wz"
    assert done["data"]["air_difference_on"] == 2.0


async def test_valve_control_offers_the_opening_of_the_radiator(hass, radio):
    devices(hass)
    entry = await setup(hass)
    other = MockConfigEntry(domain="mqtt", data={})
    other.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(config_entry_id=other.entry_id, identifiers={("mqtt", "trv_wz")})
    registry = er.async_get(hass)
    registry.async_get_or_create("climate", "mqtt", "trv_wz", device_id=device.id, config_entry=other)
    climate_id = registry.async_get_entity_id("climate", "mqtt", "trv_wz")
    opening = registry.async_get_or_create("number", "mqtt", "trv_wz_opening", device_id=device.id, config_entry=other, suggested_object_id="trv_wz_valve_opening_degree")
    registry.async_get_or_create("sensor", "mqtt", "trv_wz_battery", device_id=device.id, config_entry=other)
    # A thermostat without a valve opening: nothing to offer
    plain = dr.async_get(hass).async_get_or_create(config_entry_id=other.entry_id, identifiers={("mqtt", "trv_ku")})
    plain_id = registry.async_get_or_create("climate", "mqtt", "trv_ku", device_id=plain.id, config_entry=other).entity_id
    hass.config_entries.async_update_entry(entry, options={"heaters": [climate_id, plain_id, KU]})
    await hass.async_block_till_done()

    flow = await hass.config_entries.options.async_init(entry.entry_id)
    page = await _page(hass, flow, "valve_control")
    shown = {str(key): (key.description or {}).get("suggested_value") for key in page["data_schema"].schema}
    assert shown["opening_1"] == opening.entity_id
    assert shown["opening_2"] is None
    assert shown["opening_3"] is None
    assert opening.entity_id in page["description_placeholders"]["found"]


async def test_ai_that_fails_keeps_the_page(hass, radio):
    devices(hass)
    entry = await setup(hass)
    hass.states.async_set("ai_task.helper", "unknown")

    async def _broken(call):
        raise HomeAssistantError("offline")

    hass.services.async_register("ai_task", "generate_data", _broken, supports_response="only")
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    await _page(hass, flow, "ai")
    page = await hass.config_entries.options.async_configure(flow["flow_id"], {"ai_entity": "ai_task.helper"})
    assert page["step_id"] == "ai"
    assert page["errors"] == {"base": "ai_failed"}


async def test_ai_with_new_heaters_asks_for_their_offsets(hass, radio):
    devices(hass)
    entry = await setup(hass)
    flow, page = await _ai_flow(hass, entry, {"reason": "Beide Heizkörper, Küche zuerst.", "heaters": [KU, WZ]})
    assert page["step_id"] == "ai_review"
    page = await hass.config_entries.options.async_configure(flow["flow_id"], {"heaters": [KU, WZ]})
    assert page["step_id"] == "offsets"


async def test_actions_exist_before_any_thermostat(hass):
    from homeassistant.setup import async_setup_component

    assert await async_setup_component(hass, DOMAIN, {})
    assert set(hass.services.async_services_for_domain(DOMAIN)) == {"reset_learning", "set_routine", "feel", "set_wellbeing", "explain_feeling"}


async def test_reconfigure_changes_the_devices_and_keeps_the_thermostat(hass, radio):
    # Another room sensor or radiator must not need the room to be deleted: its entities, its history
    # and what it has learned stay
    devices(hass)
    hass.states.async_set("sensor.regal", "20.0")
    entry = await setup(hass)
    registry = er.async_get(hass)
    before = registry.async_get(ENTITY)
    entry.runtime_data.model.trim = 7.5
    flow = await entry.start_reconfigure_flow(hass)
    assert flow["type"] is FlowResultType.FORM and flow["step_id"] == "reconfigure"
    suggested = {key.schema: key.description["suggested_value"] for key in flow["data_schema"].schema if key.description}
    assert suggested["temperature_sensor"] == SENSOR and suggested["heaters"] == [WZ, KU]  # filled with what is set

    bad = await hass.config_entries.flow.async_configure(flow["flow_id"], {"temperature_sensor": "sensor.regal"})
    assert bad["type"] is FlowResultType.FORM and bad["errors"] == {"base": "no_device"}
    done = await hass.config_entries.flow.async_configure(flow["flow_id"], {"temperature_sensor": "sensor.regal", "heaters": [KU]})
    assert done["type"] is FlowResultType.ABORT and done["reason"] == "reconfigure_successful"
    await hass.async_block_till_done()

    climate = entry.runtime_data.climate
    assert climate.conf["temperature_sensor"] == "sensor.regal"
    assert climate.conf["heaters"] == [KU]
    assert climate.conf.get("cooler") is None and climate.conf.get("window_sensor") is None  # emptied, and gone from below too
    assert "cooler" not in entry.data and "window_sensor" not in entry.data
    assert [device.entity_id for device in climate.devices] == [KU]
    assert hass.states.get(ENTITY).attributes["current_temperature"] == 20.0
    assert registry.async_get(ENTITY).id == before.id  # the same thermostat
    assert entry.runtime_data.model.trim == 7.5  # and what it had learned
    assert len(hass.config_entries.async_entries(DOMAIN)) == 1


async def test_reconfigure_asks_for_the_offsets_of_several_radiators(hass, radio):
    devices(hass)
    entry = await setup(hass, heaters=[KU], offsets={})
    flow = await entry.start_reconfigure_flow(hass)
    page = await hass.config_entries.flow.async_configure(flow["flow_id"], {"temperature_sensor": SENSOR, "heaters": [WZ, KU], "cooler": AC})
    assert page["type"] is FlowResultType.FORM and page["step_id"] == "offsets"
    done = await hass.config_entries.flow.async_configure(flow["flow_id"], {"offset_1": -1.0, "kd_1": 0.5, "offset_2": 0.0, "kd_2": 0.0})
    assert done["type"] is FlowResultType.ABORT and done["reason"] == "reconfigure_successful"
    await hass.async_block_till_done()
    climate = entry.runtime_data.climate
    assert [(device.entity_id, device.offset) for device in climate.devices if device.role == "heat"] == [(WZ, -1.0), (KU, 0.0)]
    assert climate.conf["kd_heaters"] == {WZ: 0.5, KU: 0.0}


async def test_reconfigure_refuses_a_cooler_that_is_a_heater_and_goes_on(hass, radio):
    devices(hass)
    entry = await setup(hass)
    flow = await entry.start_reconfigure_flow(hass)
    bad = await hass.config_entries.flow.async_configure(flow["flow_id"], {"temperature_sensor": SENSOR, "heaters": [WZ, AC], "cooler": AC})
    assert bad["errors"] == {"base": "cooler_is_heater"}
    done = await hass.config_entries.flow.async_configure(flow["flow_id"], {"temperature_sensor": SENSOR, "heaters": [WZ], "cooler": AC})
    assert done["type"] is FlowResultType.ABORT
    await hass.async_block_till_done()
    assert entry.runtime_data.climate.conf["heaters"] == [WZ]


async def test_a_change_of_the_data_sets_the_thermostat_up_again_also_after_a_setting_changed_live(hass, radio):
    # A setting changed on the device page is taken over without a new setup. That was told by comparing
    # the options: an update that left them alone, other devices in the data, counted as taken over too.
    devices(hass)
    hass.states.async_set("sensor.regal", "20.0")
    entry = await setup(hass)
    climate = entry.runtime_data.climate
    await entry.runtime_data.async_change(hass, entry, {"heat_comfort": 22.5})
    await hass.async_block_till_done()
    assert entry.runtime_data.climate is climate  # taken over while running
    hass.config_entries.async_update_entry(entry, data={**entry.data, "temperature_sensor": "sensor.regal"})
    await hass.async_block_till_done()
    assert entry.runtime_data.climate is not climate
    assert entry.runtime_data.climate.conf["temperature_sensor"] == "sensor.regal"
    assert entry.runtime_data.climate.conf["heat_comfort"] == 22.5


async def test_two_settings_changed_in_a_row_need_no_new_setup_and_the_settings_menu_still_does(hass, radio):
    devices(hass)
    entry = await setup(hass)
    climate = entry.runtime_data.climate
    await entry.runtime_data.async_change(hass, entry, {"heat_comfort": 22.5})
    await entry.runtime_data.async_change(hass, entry, {"heat_eco": 18.5})
    await entry.runtime_data.async_change(hass, entry, {"heat_eco": 18.5})  # nothing new: nothing is announced
    await hass.async_block_till_done()
    assert entry.runtime_data.climate is climate and entry.runtime_data.live_changes == 0
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    await _page(hass, flow, "outdoor")
    await hass.config_entries.options.async_configure(flow["flow_id"], {"outdoor_off_above": 21, "outdoor_on_below": 17})
    await _page(hass, flow, "save")
    await hass.async_block_till_done()
    assert entry.runtime_data.climate is not climate
    assert entry.runtime_data.climate.conf["outdoor_off_above"] == 21


async def test_a_setting_changed_while_the_thermostat_is_still_being_set_up_does_not_swallow_the_next_new_setup(hass, radio):
    # The entry announces its updates only once the setup is through. A setting changed on the device page
    # before that (an automation right after a start or a reload) was counted as "still to be announced",
    # nobody ever announced it, and the next change that needs a new setup was taken for that one: the
    # thermostat went on with the old devices until the next restart.
    from custom_components.thermgenie import time as time_platform

    devices(hass)
    hass.states.async_set("sensor.regal", "20.0")
    original = time_platform.async_setup_entry

    async def early_change(hass, entry, async_add_entities):
        await entry.runtime_data.async_change(hass, entry, {"heat_comfort": 22.5})
        await original(hass, entry, async_add_entities)

    with patch.object(time_platform, "async_setup_entry", early_change):
        entry = await setup(hass)
    climate = entry.runtime_data.climate
    assert climate.conf["heat_comfort"] == 22.5  # taken over while running
    assert entry.runtime_data.live_changes == 0
    hass.config_entries.async_update_entry(entry, data={**entry.data, "temperature_sensor": "sensor.regal"})
    await hass.async_block_till_done()
    assert entry.runtime_data.climate is not climate
    assert entry.runtime_data.climate.conf["temperature_sensor"] == "sensor.regal"
