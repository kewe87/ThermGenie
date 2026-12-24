"""Tests of what the review for 0.8.21 found: edges of the valve control, of sensors and of the settings."""

from datetime import timedelta
from math import isfinite
from unittest.mock import patch

from homeassistant.core import State
from pytest_homeassistant_custom_component.common import async_fire_time_changed, mock_restore_cache

from custom_components.thermgenie.valves import valve_position, waste_heat

from .test_climate import CLOSE_WZ, ENTITY, HUMIDITY, KU, OPEN_WZ, SENSOR, WINDOW, WZ, _later, _page, devices, radio, service, setup, valves  # noqa: F401


async def test_warming_up_opens_a_strong_radiator_to_its_largest_opening_before_the_model_plans(hass, radio):
    # The warm-up asks for the largest opening. While the simple regulator was in charge, which it is
    # after every start, that was scaled down once more: 30 % became 9 %, less than a bedroom valve
    # needs to let anything through, and a cold room stayed in its warm-up for good.
    devices(hass)
    valves(hass)
    hass.states.async_set(SENSOR, "16.0")
    entry = await setup(hass, valve_control={WZ: OPEN_WZ}, valve_max=30.0)
    await service(hass, "set_temperature", temperature=21.0, hvac_mode="heat")
    planner = entry.runtime_data.climate._planner
    assert planner.warming and planner.mode == "pi"
    assert radio.numbers(OPEN_WZ)[-1] == 30.0
    assert max(radio.numbers(OPEN_WZ)) <= 30.0


async def test_the_simple_regulator_still_works_within_the_largest_opening(hass, radio):
    devices(hass)
    valves(hass)
    hass.states.async_set(SENSOR, "20.7")  # close to the target: no warm-up, the simple regulator decides
    entry = await setup(hass, valve_control={WZ: OPEN_WZ}, valve_max=30.0)
    await service(hass, "set_temperature", temperature=21.0, hvac_mode="heat")
    planner = entry.runtime_data.climate._planner
    assert not planner.warming and planner.mode == "pi"
    assert 0 < radio.numbers(OPEN_WZ)[-1] < 30.0


async def test_warming_up_is_over_once_the_valve_control_stops_planning(hass, radio):
    # Switched off or the window opened in the middle of a warm-up, the card and the history went on
    # saying "warming" with the valve shut, and the next start took the warm-up up again where it stood
    devices(hass)
    valves(hass)
    hass.states.async_set(SENSOR, "16.0")
    entry = await setup(hass, valve_control={WZ: OPEN_WZ})
    await service(hass, "set_temperature", temperature=21.0, hvac_mode="heat")
    assert hass.states.get(ENTITY).attributes["valve_control"]["warming"] is True
    await service(hass, "set_hvac_mode", hvac_mode="off")
    status = hass.states.get(ENTITY).attributes["valve_control"]
    assert (status["control"], status["warming"]) == ("closed", False)
    assert entry.runtime_data.climate._planner.warming is False


async def test_a_valve_opening_with_a_name_of_its_own_is_not_overwritten_with_the_closing_degree(hass, radio):
    # The closing degree is found by the name of the opening degree. A number named differently
    # was taken for both: the opening was sent and right after it 100 minus the opening.
    devices(hass)
    hass.states.async_set("number.bad_ventil", "0")
    hass.states.async_set(SENSOR, "16.0")
    entry = await setup(hass, valve_control={WZ: "number.bad_ventil"})
    await service(hass, "set_temperature", temperature=21.0, hvac_mode="heat")
    climate = entry.runtime_data.climate
    assert climate.devices[0].closing is None
    assert radio.numbers("number.bad_ventil")[-1] == climate._planner.last_valve == 100.0


async def test_a_reading_that_is_not_a_number_counts_as_no_reading(hass, radio, freezer):
    # "nan" and "inf" are floats for Python. A room at nan degrees filled the sum of the regulator to
    # its limit and sent the setpoint to the top, under valve control the valve opened fully.
    devices(hass)
    valves(hass)
    hass.states.async_set(SENSOR, "20.8")
    entry = await setup(hass, valve_control={WZ: OPEN_WZ})
    await service(hass, "set_temperature", temperature=21.0, hvac_mode="heat")
    climate = entry.runtime_data.climate
    before = (radio.numbers(OPEN_WZ)[-1], radio.setpoints(KU)[-1])
    for broken in ("nan", "inf", "-inf"):
        hass.states.async_set(SENSOR, broken)
        await hass.async_block_till_done()
        assert climate.real_temperature() is None
        await _later(hass, freezer, 4)
        assert hass.states.get(ENTITY).attributes["current_temperature"] is None
    assert (radio.numbers(OPEN_WZ)[-1], radio.setpoints(KU)[-1]) == before  # a gap of twelve minutes: everything stays
    regulator = climate.devices[1].regulator
    assert isfinite(regulator.integral) and abs(regulator.integral) < 5
    assert isfinite(climate._planner.pi_integral)


async def test_valves_and_power_sensors_that_report_no_number_are_left_out(hass):
    hass.states.async_set("sensor.ventil", "nan")
    hass.states.async_set("sensor.pc", "inf", {"unit_of_measurement": "W"})
    hass.states.async_set("sensor.drucker", "120", {"unit_of_measurement": "W"})
    assert valve_position(hass, "sensor.ventil") is None
    assert waste_heat(hass, ["sensor.pc"]) is None
    assert waste_heat(hass, ["sensor.pc", "sensor.drucker"]) == 120.0


async def test_a_humidity_that_cannot_be_is_not_calculated_with(hass, radio):
    # A humidity of zero was left out, a negative one (a sensor glitch) raised a math error in the dew
    # point: the state of the thermostat could not be written and the round ended as an internal fault
    devices(hass)
    hass.states.async_set(HUMIDITY, "-3")
    entry = await setup(hass, humidity_sensor=HUMIDITY, reference_heat="comfort")
    await service(hass, "set_temperature", temperature=21.0, hvac_mode="heat")
    state = hass.states.get(ENTITY)
    assert state.state == "heat"
    assert state.attributes["current_temperature"] == 21.0
    assert state.attributes.get("current_humidity") is None
    assert state.attributes["faults"] == []
    assert entry.runtime_data.climate.comfort_values()["dew_point"] is None


async def test_a_window_contact_that_only_changes_an_attribute_does_not_start_the_delay_again(hass, radio, freezer):
    # Some contacts carry attributes that change with the window where it is (signal, battery, how sure
    # the value is). Each such change started the delay again, and after it everything was sent anew.
    devices(hass)
    await setup(hass)
    await service(hass, "set_temperature", temperature=21.0, hvac_mode="heat")
    hass.states.async_set(WINDOW, "on", {"value_state": "restored"})
    await hass.async_block_till_done()
    freezer.tick(timedelta(seconds=100))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert hass.states.get(ENTITY).attributes["blocked_by"] is None
    hass.states.async_set(WINDOW, "on", {"value_state": "valid"})
    await hass.async_block_till_done()
    freezer.tick(timedelta(seconds=25))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert hass.states.get(ENTITY).attributes["blocked_by"] == "window"  # 125 s after it opened


async def test_an_attribute_of_an_open_window_does_not_send_everything_again(hass, radio, freezer):
    devices(hass)
    valves(hass)
    await setup(hass, valve_control={WZ: OPEN_WZ})
    await service(hass, "set_temperature", temperature=21.0, hvac_mode="heat")
    hass.states.async_set(WINDOW, "on", {"value_state": "valid"})
    await hass.async_block_till_done()
    freezer.tick(timedelta(seconds=125))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert hass.states.get(ENTITY).attributes["blocked_by"] == "window"
    radio.calls.clear()
    hass.states.async_set(WINDOW, "on", {"value_state": "uncertain"})
    await hass.async_block_till_done()
    freezer.tick(timedelta(seconds=125))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert radio.calls == []


async def test_a_room_sensor_that_dies_while_nothing_is_regulated_is_still_a_fault(hass, radio, freezer):
    # Whether the sensor is alive was only looked at on the way to a setpoint. Off, with the window open
    # or on a warm day nobody looked: a dead sensor showed no fault, and the frost watch of a locked room
    # went blind without a word
    devices(hass)
    await setup(hass)
    assert hass.states.get(ENTITY).state == "off"
    hass.states.async_set(SENSOR, "unavailable")
    await _later(hass, freezer, 6)
    assert hass.states.get(ENTITY).attributes["sensor_stale"] is False  # a short gap is no outage
    await _later(hass, freezer, 11)
    await _later(hass, freezer, 6)
    state = hass.states.get(ENTITY)
    assert state.attributes["sensor_stale"] is True
    assert {"kind": "sensor"} in state.attributes["faults"]
    assert hass.states.get("binary_sensor.wohnbereich_fault").state == "on"


async def test_a_sensor_that_comes_back_while_the_thermostat_is_off_ends_the_fault(hass, radio, freezer):
    devices(hass)
    await setup(hass)
    await service(hass, "set_temperature", temperature=21.0, hvac_mode="heat")
    hass.states.async_set(SENSOR, "unavailable")
    await _later(hass, freezer, 16)
    await _later(hass, freezer, 6)
    assert hass.states.get(ENTITY).attributes["sensor_stale"] is True
    await service(hass, "set_hvac_mode", hvac_mode="off")
    hass.states.async_set(SENSOR, "20.0")
    await hass.async_block_till_done()
    await _later(hass, freezer, 6)
    state = hass.states.get(ENTITY)
    assert state.attributes["sensor_stale"] is False
    assert state.attributes["faults"] == []


async def test_a_radiator_taken_out_of_the_room_takes_its_valves_and_values_along(hass, radio):
    # The settings kept the valve sensor, the valve opening, the offset and the brake of a radiator that
    # was taken out. The heating lock went on watching its valve and closed the room for a radiator
    # that is not part of it any more.
    devices(hass)
    valves(hass)
    hass.states.async_set("sensor.ventil_wz", "0")
    hass.states.async_set("sensor.ventil_ku", "0")
    entry = await setup(
        hass,
        valves={WZ: "sensor.ventil_wz", KU: "sensor.ventil_ku"},
        valve_control={WZ: OPEN_WZ},
        kd_heaters={WZ: 0.5, KU: 0.7},
    )
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    await _page(hass, flow, "devices")
    await hass.config_entries.options.async_configure(flow["flow_id"], {"temperature_sensor": SENSOR, "heaters": [KU], "window_sensor": WINDOW})
    done = await _page(hass, flow, "save")
    assert done["data"]["valves"] == {KU: "sensor.ventil_ku"}
    assert done["data"]["valve_control"] == {}
    assert done["data"]["offsets"] == {} and done["data"]["kd_heaters"] == {}
    await hass.async_block_till_done()
    climate = entry.runtime_data.climate
    assert climate.lock._valve() == 0.0
    hass.states.async_set("sensor.ventil_wz", "80")  # the radiator that left the room opens
    await hass.async_block_till_done()
    assert climate.lock._valve() == 0.0


async def test_a_restart_in_the_middle_of_a_warm_up_goes_on_with_the_largest_opening(hass, radio):
    devices(hass)
    valves(hass)
    hass.states.async_set(SENSOR, "16.0")
    mock_restore_cache(hass, [State(ENTITY, "heat", {"profiles": {"heat": {"target": 19.0, "preset": "none"}}, "profile": "heat"})])
    await setup(hass, valve_control={WZ: OPEN_WZ}, valve_max=30.0)
    assert hass.states.get(ENTITY).state == "heat"
    assert radio.numbers(OPEN_WZ)[-1] == 30.0
    assert radio.numbers(CLOSE_WZ)[-1] == 70.0


async def test_the_calculated_sensors_are_gone_while_a_sensor_they_are_calculated_from_is_gone(hass, radio):
    devices(hass)
    hass.states.async_set(HUMIDITY, "55")
    await setup(hass, humidity_sensor=HUMIDITY)
    assert float(hass.states.get("sensor.wohnbereich_dew_point").state) > 0
    hass.states.async_set(HUMIDITY, "unavailable")
    await hass.async_block_till_done()
    for name in ("dew_point", "humidex", "comfort_temperature"):
        assert hass.states.get(f"sensor.wohnbereich_{name}").state == "unavailable"
    assert hass.states.get(ENTITY).state == "off"  # the thermostat itself stays usable
    hass.states.async_set(HUMIDITY, "unknown")  # there, but without a value yet
    await hass.async_block_till_done()
    assert hass.states.get("sensor.wohnbereich_dew_point").state == "unknown"
    hass.states.async_set(HUMIDITY, "55")
    hass.states.async_set(SENSOR, "unavailable")
    await hass.async_block_till_done()
    assert hass.states.get("sensor.wohnbereich_dew_point").state == "unavailable"
    hass.states.async_set(SENSOR, "21.0")
    await hass.async_block_till_done()
    assert float(hass.states.get("sensor.wohnbereich_dew_point").state) > 0


async def test_a_radiator_that_is_not_there_yet_after_a_start_does_not_get_its_valve_opened_wide(hass, radio):
    # After a start the radiators come back one after the other, the valve opening of a radiator a moment
    # before the radiator itself. A radiator not judged yet counted as "the device decides": its valve got
    # the largest opening, and the plan closed it again seconds later. Seen at nearly every start, the
    # motor of the living room valve ran to 100 % and back for nothing (24 Dec 17:28: 0 -> 100 -> 0).
    devices(hass)
    hass.states.async_set(WZ, "unavailable")
    hass.states.async_set(OPEN_WZ, "0")
    hass.states.async_set(CLOSE_WZ, "100")
    hass.states.async_set("number.ku_valve_opening_degree", "0")
    hass.states.async_set("number.ku_valve_closing_degree", "100")
    mock_restore_cache(hass, [State(ENTITY, "heat", {"profiles": {"heat": {"target": 21.0, "preset": "none"}}, "profile": "heat"})])
    await setup(hass, valve_control={WZ: OPEN_WZ, KU: "number.ku_valve_opening_degree"})
    assert hass.states.get(ENTITY).state == "heat"
    assert 100.0 not in radio.numbers(OPEN_WZ)
    # once it is there it follows the plan of the room like the other one
    hass.states.async_set(WZ, "heat", {"hvac_modes": ["off", "heat"], "min_temp": 4.5, "max_temp": 30.5})
    await hass.async_block_till_done()
    assert 100.0 not in radio.numbers(OPEN_WZ)
    assert hass.states.get(ENTITY).attributes["faults"] == []


async def test_a_radiator_that_never_shows_up_after_a_start_is_handed_to_the_device_once_the_wait_is_over(hass, radio, freezer):
    # The valve is only left alone while the radiator can still be on its way, as long as a room sensor is
    # awaited. A radiator that stays away for good gets what it got before: its valve is handed to the
    # device within the largest opening, so a device that still works on its own can heat.
    devices(hass)
    hass.states.async_set(WZ, "unavailable")
    hass.states.async_set(OPEN_WZ, "0")
    hass.states.async_set(CLOSE_WZ, "100")
    mock_restore_cache(hass, [State(ENTITY, "heat", {"profiles": {"heat": {"target": 21.0, "preset": "none"}}, "profile": "heat"})])
    await setup(hass, valve_control={WZ: OPEN_WZ})
    freezer.tick(timedelta(minutes=14))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert radio.numbers(OPEN_WZ) == []
    freezer.tick(timedelta(minutes=7))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert radio.numbers(OPEN_WZ)[-1] == 100.0


async def test_the_start_of_24_december_in_the_order_it_was_recorded_leaves_the_valve_alone(hass, radio):
    # 17:27:33 the thermostat is set up, radiator and valve still unknown. 17:28:32.727 the room sensor is
    # back and starts a round, .862 the closing degree and .863 the opening degree arrive, .864 the radiator,
    # .957 the round is through. A change of the opening degree starts no round of its own: the round of
    # the room sensor had found the radiator missing and, a command to the other radiator later, its
    # opening degree there. 17:28:34 the valve stood at 100 %, 17:28:36 at 0 again.
    from custom_components.thermgenie.climate import ThermGenieClimate

    devices(hass)
    for entity in (WZ, OPEN_WZ, CLOSE_WZ, SENSOR):
        hass.states.async_set(entity, "unknown")
    mock_restore_cache(hass, [State(ENTITY, "heat", {"profiles": {"heat": {"target": 21.0, "preset": "none"}}, "profile": "heat"})])
    await setup(hass, valve_control={WZ: OPEN_WZ})
    assert radio.numbers(OPEN_WZ) == []
    send = ThermGenieClimate._async_call

    async def valve_reports_meanwhile(self, service, device, data):
        hass.states.async_set(CLOSE_WZ, "100")
        hass.states.async_set(OPEN_WZ, "0")
        await send(self, service, device, data)

    with patch.object(ThermGenieClimate, "_async_call", valve_reports_meanwhile):
        hass.states.async_set(SENSOR, "21.0")
        await hass.async_block_till_done()
    assert radio.setpoints(KU) == [21.0]  # the round was under way when the valve reported
    assert radio.numbers(OPEN_WZ) == []
    hass.states.async_set(WZ, "heat", {"hvac_modes": ["off", "heat"], "min_temp": 4.5, "max_temp": 30.5})
    await hass.async_block_till_done()
    assert 100.0 not in radio.numbers(OPEN_WZ)
    assert hass.states.get(ENTITY).attributes["faults"] == []
