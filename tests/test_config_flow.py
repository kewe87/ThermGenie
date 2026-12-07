"""Every branch of the setup wizard and the settings that the climate tests do not walk through."""

from homeassistant.config_entries import SOURCE_USER
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr, entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.thermgenie.const import DOMAIN

from .test_climate import AC, KU, SENSOR, WZ, _ai_flow, _page, devices, radio, setup  # noqa: F401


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
