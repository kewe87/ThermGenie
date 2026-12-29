"""Tests of the thermostat and its mask."""

from datetime import timedelta
from unittest.mock import patch

from homeassistant.config_entries import SOURCE_USER
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, ServiceCall, State, SupportsResponse
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr, entity_registry as er, selector
from homeassistant.util import dt as dt_util
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed, mock_restore_cache

from custom_components.thermgenie.climate import ThermGenieClimate
from custom_components.thermgenie.const import DOMAIN

ENTITY = "climate.wohnbereich"
WZ = "climate.wz"
KU = "climate.ku"
AC = "climate.ac"
TC = "climate.az"
SENSOR = "sensor.couch"
WINDOW = "binary_sensor.fenster"
OUTDOOR = "sensor.aussen"
HUMIDITY = "sensor.feuchte"


class Radio:
    """Records what would go over the radio."""

    def __init__(self):
        self.calls = []
        self.fail = set()

    def setpoints(self, entity):
        return [c[2]["temperature"] for c in self.calls if c[0] == entity and c[1] == "set_temperature"]

    def numbers(self, entity):
        return [c[2]["value"] for c in self.calls if c[0] == entity and c[1] == "set_value"]

    def modes(self, entity):
        return [c[2]["hvac_mode"] for c in self.calls if c[0] == entity and c[1] == "set_hvac_mode"]


@pytest.fixture
async def radio(hass: HomeAssistant):
    """Replace the device commands. The devices follow like real ones."""
    rec = Radio()

    async def _call(self, service, device, data):
        if device.entity_id in rec.fail:
            raise HomeAssistantError("radio dead")
        rec.calls.append((device.entity_id, service, data))
        if service == "set_hvac_mode":
            old = hass.states.get(device.entity_id)
            hass.states.async_set(device.entity_id, data["hvac_mode"], old.attributes)

    async def _number(self, entity, value):
        if entity in rec.fail:
            raise HomeAssistantError("radio dead")
        rec.calls.append((entity, "set_value", {"value": value}))
        hass.states.async_set(entity, str(value))

    with patch.object(ThermGenieClimate, "_async_call", _call), patch.object(ThermGenieClimate, "_async_number", _number):
        yield rec


def devices(hass):
    attrs = {"hvac_modes": ["off", "heat"], "min_temp": 4.5, "max_temp": 30.5}
    hass.states.async_set(WZ, "heat", attrs)
    hass.states.async_set(KU, "heat", attrs)
    hass.states.async_set(AC, "off", {"hvac_modes": ["off", "cool", "heat"], "min_temp": 16, "max_temp": 30})
    hass.states.async_set(TC, "heat", {"hvac_modes": ["heat"], "min_temp": 6.0, "max_temp": 30})
    hass.states.async_set(SENSOR, "21.0")
    hass.states.async_set(WINDOW, "off")
    hass.states.async_set(OUTDOOR, "5")


async def setup(hass, **extra):
    data = {
        "temperature_sensor": SENSOR,
        "heaters": [WZ, KU],
        "cooler": AC,
        "offsets": {WZ: -0.5, KU: 0.0},
        "window_sensor": WINDOW,
        "outdoor_sensor": OUTDOOR,
        **extra,
    }
    entry = MockConfigEntry(domain=DOMAIN, title="Wohnbereich", data=data)
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def service(hass, name, **data):
    await hass.services.async_call("climate", name, {"entity_id": ENTITY, **data}, blocking=True)
    await hass.async_block_till_done()


async def test_new_thermostat_starts_off_and_closes_everything(hass, radio):
    devices(hass)
    await setup(hass)
    assert hass.states.get(ENTITY).state == "off"
    assert radio.modes(WZ) == ["off"]
    assert radio.modes(KU) == ["off"]
    assert radio.modes(AC) == []  # already off


async def test_heating_applies_the_offset_per_radiator(hass, radio):
    devices(hass)
    await setup(hass)
    await service(hass, "set_temperature", temperature=21.0)
    radio.calls.clear()
    await service(hass, "set_hvac_mode", hvac_mode="heat")
    assert radio.setpoints(WZ) == [20.5]  # room is 0.5 K above 20.5, shift rounds back up
    assert radio.setpoints(KU) == [21.0]
    assert radio.modes(AC) == []


async def test_room_below_target_raises_both_commands(hass, radio):
    devices(hass)
    hass.states.async_set(SENSOR, "19.0")
    await setup(hass)
    await service(hass, "set_temperature", temperature=21.0, hvac_mode="heat")
    assert radio.setpoints(KU)[-1] > 21.0
    assert radio.setpoints(WZ)[-1] > 20.5


async def test_cooling_never_touches_heaters_and_vice_versa(hass, radio):
    devices(hass)
    hass.states.async_set(SENSOR, "27.0")
    await setup(hass)
    radio.calls.clear()
    await service(hass, "set_temperature", temperature=24.0, hvac_mode="cool")
    assert radio.modes(AC) == ["cool"]
    assert radio.setpoints(AC)[-1] < 24.0
    assert radio.setpoints(WZ) == []
    assert radio.setpoints(KU) == []


async def test_cooler_started_behind_our_back_in_winter_is_stopped(hass, radio):
    devices(hass)
    await setup(hass)
    await service(hass, "set_hvac_mode", hvac_mode="heat")
    radio.calls.clear()
    hass.states.async_set(AC, "cool", hass.states.get(AC).attributes)
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(minutes=6))
    await hass.async_block_till_done()
    assert radio.modes(AC) == ["off"]


async def test_valve_without_off_mode_gets_the_lowest_setpoint_once(hass, radio):
    devices(hass)
    await setup(hass, heaters=[TC], cooler=None, offsets={})
    assert radio.setpoints(TC) == [6.0]
    assert radio.modes(TC) == []
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(minutes=6))
    await hass.async_block_till_done()
    assert radio.setpoints(TC) == [6.0]


async def test_dead_device_does_not_block_the_others(hass, radio):
    devices(hass)
    hass.states.async_set(WZ, "unavailable")
    hass.states.async_set(SENSOR, "19.0")
    await setup(hass)
    await service(hass, "set_temperature", temperature=21.0, hvac_mode="heat")
    assert radio.setpoints(WZ) == []
    assert radio.setpoints(KU)
    assert hass.states.get(ENTITY).attributes["devices"][WZ]["available"] is False


async def test_device_gets_its_command_when_it_comes_back(hass, radio):
    devices(hass)
    attrs = hass.states.get(WZ).attributes
    hass.states.async_set(WZ, "unavailable")
    await setup(hass)
    await service(hass, "set_temperature", temperature=21.0, hvac_mode="heat")
    hass.states.async_set(WZ, "heat", attrs)
    await hass.async_block_till_done()
    assert radio.setpoints(WZ)


async def test_failed_command_is_repeated_in_the_next_cycle(hass, radio):
    devices(hass)
    await setup(hass)
    radio.fail.add(KU)
    await service(hass, "set_temperature", temperature=21.0, hvac_mode="heat")
    assert radio.setpoints(WZ)
    assert radio.setpoints(KU) == []
    radio.fail.clear()
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(minutes=6))
    await hass.async_block_till_done()
    assert radio.setpoints(KU)


async def test_no_radio_command_while_nothing_changes(hass, radio):
    devices(hass)
    await setup(hass, kp=0.0, ki=0.0)
    await service(hass, "set_temperature", temperature=21.0, hvac_mode="heat")
    radio.calls.clear()
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(minutes=6))
    await hass.async_block_till_done()
    assert radio.calls == []


async def test_a_calm_sensor_lives_on_through_the_humidity_of_its_device(hass, radio, freezer):
    registry = er.async_get(hass)
    entry = MockConfigEntry(domain="sensor")
    entry.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(config_entry_id=entry.entry_id, identifiers={("test", "thermostat")})
    for entity in (SENSOR, HUMIDITY):
        domain, name = entity.split(".")
        registry.async_get_or_create(domain, "test", name, suggested_object_id=name, device_id=device.id)
    devices(hass)
    hass.states.async_set(HUMIDITY, "50")
    await setup(hass, humidity_sensor=HUMIDITY)
    await service(hass, "set_temperature", temperature=21.0, hvac_mode="heat")
    for _ in range(3):
        freezer.tick(timedelta(minutes=100))
        hass.states.async_set(HUMIDITY, "50")
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
    assert hass.states.get(ENTITY).attributes["sensor_stale"] is False
    freezer.tick(timedelta(minutes=130))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert hass.states.get(ENTITY).attributes["sensor_stale"] is True


async def test_humidity_of_another_device_says_nothing_about_the_room_sensor(hass, radio, freezer):
    devices(hass)
    hass.states.async_set(HUMIDITY, "50")
    await setup(hass, humidity_sensor=HUMIDITY)
    await service(hass, "set_temperature", temperature=21.0, hvac_mode="heat")
    for _ in range(2):
        freezer.tick(timedelta(minutes=70))
        hass.states.async_set(HUMIDITY, "50")
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
    assert hass.states.get(ENTITY).attributes["sensor_stale"] is True



async def test_silent_sensor_is_logged_once_and_its_return_too(hass, radio, freezer, caplog):
    devices(hass)
    await setup(hass)
    await service(hass, "set_temperature", temperature=21.0, hvac_mode="heat")
    for _ in range(3):
        freezer.tick(timedelta(minutes=130))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
    assert hass.states.get(ENTITY).attributes["sensor_stale"] is True
    assert caplog.text.count("went silent") == 1
    hass.states.async_set(SENSOR, "20.5")
    freezer.tick(timedelta(minutes=10))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert hass.states.get(ENTITY).attributes["sensor_stale"] is False
    assert caplog.text.count("is back") == 1

async def test_silent_humidity_is_not_used_any_more(hass, radio, freezer):
    devices(hass)
    hass.states.async_set(HUMIDITY, "50")
    await setup(hass, humidity_sensor=HUMIDITY)
    await service(hass, "set_temperature", temperature=21.0, hvac_mode="heat")
    assert hass.states.get(ENTITY).attributes["current_humidity"] == 50
    freezer.tick(timedelta(minutes=721))
    hass.states.async_set(SENSOR, "20.0")
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert hass.states.get(ENTITY).attributes.get("current_humidity") is None
    assert hass.states.get(ENTITY).attributes["sensor_stale"] is False
    hass.states.async_set(HUMIDITY, "51")
    await hass.async_block_till_done()
    assert hass.states.get(ENTITY).attributes["current_humidity"] == 51


async def test_silent_outdoor_sensor_lifts_the_warm_day_block(hass, radio, freezer):
    devices(hass)
    hass.states.async_set(OUTDOOR, "25.0")
    await setup(hass, outdoor_sensor=OUTDOOR)
    await service(hass, "set_temperature", temperature=21.0, hvac_mode="heat")
    for _ in range(4):
        freezer.tick(timedelta(minutes=20))
        hass.states.async_set(OUTDOOR, "25.0")
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
    assert hass.states.get(ENTITY).attributes["blocked_by"] == "outdoor"
    freezer.tick(timedelta(minutes=721))
    hass.states.async_set(SENSOR, "20.0")
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert hass.states.get(ENTITY).attributes["blocked_by"] is None


async def _later(hass, freezer, minutes):
    freezer.tick(timedelta(minutes=minutes))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


async def test_silent_sensor_falls_back_to_the_plain_target(hass, radio, freezer):
    devices(hass)
    hass.states.async_set(SENSOR, "unavailable")
    await setup(hass)
    await service(hass, "set_temperature", temperature=21.0, hvac_mode="heat")
    # Right after the start the sensor is simply not there yet: nothing is decided without it
    assert radio.setpoints(KU) == [] and radio.setpoints(WZ) == []
    assert hass.states.get(ENTITY).attributes["sensor_stale"] is False
    await _later(hass, freezer, 16)
    assert radio.setpoints(KU)[-1] == 21.0
    assert radio.setpoints(WZ)[-1] == 20.5
    assert hass.states.get(ENTITY).attributes["sensor_stale"] is True


async def test_a_sensor_arriving_after_the_start_is_used_at_once(hass, radio, freezer):
    devices(hass)
    hass.states.async_set(SENSOR, "unavailable")
    await setup(hass)
    await service(hass, "set_temperature", temperature=21.0, hvac_mode="heat")
    assert radio.setpoints(KU) == []
    hass.states.async_set(SENSOR, "20.0")  # no waiting for the next round
    await hass.async_block_till_done()
    assert radio.setpoints(KU) != []
    assert hass.states.get(ENTITY).attributes["sensor_stale"] is False


async def test_a_sensor_away_for_a_moment_is_no_outage(hass, radio, freezer):
    # Bedroom 4 Dec 07:09: Zigbee2MQTT started again, the thermostat was back a moment before the room
    # sensor, the room counted as without a sensor and the valve was handed to the device wide open
    devices(hass)
    valves(hass)
    hass.states.async_set(SENSOR, "19.0")
    entry = await setup(hass, valve_control={WZ: OPEN_WZ})
    await service(hass, "set_temperature", temperature=21.0, hvac_mode="heat")
    planned = (radio.numbers(OPEN_WZ)[-1], radio.numbers(CLOSE_WZ)[-1])
    assert planned == (100.0, 0.0)  # a cold room: wide open, and not left to the device
    setpoint = radio.setpoints(WZ)[-1]
    radio.calls.clear()
    hass.states.async_set(SENSOR, "unavailable")
    hass.states.async_set(WZ, "unavailable")
    await hass.async_block_till_done()
    hass.states.async_set(WZ, "heat", {"hvac_modes": ["off", "heat"], "min_temp": 4.5, "max_temp": 30.5})  # the device is back first
    await hass.async_block_till_done()
    await entry.runtime_data.climate.async_regulate_now()
    assert hass.states.get(ENTITY).attributes["sensor_stale"] is False
    assert 100.0 not in radio.numbers(CLOSE_WZ)  # the plan still holds the valve
    assert (float(hass.states.get(OPEN_WZ).state), float(hass.states.get(CLOSE_WZ).state)) == planned
    assert set(radio.setpoints(WZ)) <= {setpoint}
    await _later(hass, freezer, 16)  # still gone: now it is an outage
    assert hass.states.get(ENTITY).attributes["sensor_stale"] is True
    assert (radio.numbers(OPEN_WZ)[-1], radio.numbers(CLOSE_WZ)[-1]) == (100.0, 100.0)


async def test_open_window_goes_to_frost_after_the_delay_and_back(hass, radio):
    devices(hass)
    hass.states.async_set(SENSOR, "21.0")
    await setup(hass)
    await service(hass, "set_temperature", temperature=21.0, hvac_mode="heat")
    radio.calls.clear()
    hass.states.async_set(WINDOW, "on")
    await hass.async_block_till_done()
    assert radio.setpoints(KU) == []
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=121))
    await hass.async_block_till_done()
    assert radio.setpoints(KU) == [7.0]
    assert hass.states.get(ENTITY).attributes["blocked_by"] == "window"
    hass.states.async_set(WINDOW, "off")
    await hass.async_block_till_done()
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=152))
    await hass.async_block_till_done()
    assert radio.setpoints(KU)[-1] == 21.0
    assert hass.states.get(ENTITY).attributes["blocked_by"] is None


async def test_after_airing_the_room_warms_up_gently(hass, radio, freezer):
    devices(hass)
    hass.states.async_set(SENSOR, "21.0")
    await setup(hass)
    await service(hass, "set_temperature", temperature=21.0, hvac_mode="heat")
    hass.states.async_set(WINDOW, "on")
    freezer.tick(timedelta(seconds=121))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    hass.states.async_set(SENSOR, "18.0")  # aired: the air is cold, the walls are not
    hass.states.async_set(WINDOW, "off")
    await hass.async_block_till_done()
    radio.calls.clear()
    freezer.tick(timedelta(seconds=152))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert hass.states.get(ENTITY).attributes["recovering"] is True
    assert radio.setpoints(KU)[-1] < 20.0  # no full power chase after the cold air
    for _ in range(40):  # four hours later the ramp has arrived
        freezer.tick(timedelta(minutes=6))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
    assert hass.states.get(ENTITY).attributes["recovering"] is False


async def test_after_a_long_airing_the_walls_are_cold_and_the_room_is_heated_at_once(hass, radio, freezer):
    # Bath 29 Dec 19:11 to 20:46: open for 95 minutes, 22.9 down to 21.1 for a target of 23, and the
    # valve at 15 % for the gentle way back
    devices(hass)
    hass.states.async_set(SENSOR, "21.0")
    entry = await setup(hass)
    await service(hass, "set_temperature", temperature=21.0, hvac_mode="heat")
    for minutes, gentle in ((20, True), (95, False)):
        hass.states.async_set(WINDOW, "on")
        freezer.tick(timedelta(seconds=121))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
        freezer.tick(timedelta(minutes=minutes))
        hass.states.async_set(SENSOR, "19.0")
        hass.states.async_set(WINDOW, "off")
        await hass.async_block_till_done()
        freezer.tick(timedelta(seconds=152))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
        assert entry.runtime_data.climate.recovering is gentle, minutes
        assert (entry.runtime_data.climate._control_target(dt_util.utcnow()) == 21.0) is not gentle


async def test_the_gentle_way_back_ends_after_an_hour_and_a_half(hass, radio):
    # Living room 29 Dec 12:55: learned to rise by 0.5 K an hour, two hours later still below the target
    # with the valves closed
    devices(hass)
    hass.states.async_set(SENSOR, "19.9")
    entry = await setup(hass)
    await service(hass, "set_temperature", temperature=21.5, hvac_mode="heat")
    climate = entry.runtime_data.climate
    entry.runtime_data.airing.rate = 0.5
    now = dt_util.utcnow()
    climate._start_recovery(now)
    assert climate._control_target(now + timedelta(minutes=80)) < 21.0
    assert climate.recovering
    assert climate._control_target(now + timedelta(minutes=91)) == 21.5
    assert not climate.recovering
    assert entry.runtime_data.airing.watch is None, "it did not arrive by itself: nothing to learn"


async def test_in_wellbeing_the_target_drifting_by_half_a_degree_does_not_end_the_gentle_warm_up(hass, radio):
    # Living room 3 Dec 17:47: aired down to 19.2 for a target of 22; 6.6 minutes later an answer to the
    # feeling question raised the learned target to 22.5, the gentle way back ended and the valve opened
    # to 70 %. The hour of the day moves the target the same way
    devices(hass)
    hass.states.async_set(SENSOR, "19.2")
    entry = await setup(hass)
    await service(hass, "set_temperature", temperature=22.0, hvac_mode="heat")
    climate = entry.runtime_data.climate
    climate.wellbeing = True
    now = dt_util.utcnow()
    climate._start_recovery(now)
    assert climate.recovering
    climate._profiles["heat"]["target"] = 22.5  # what feels right moved on
    assert climate._control_target(now + timedelta(minutes=7)) < 20.0
    assert climate.recovering
    await climate.async_feel("cold")  # an answer is a new wish: it ends the gentle way
    assert not climate.recovering


async def test_the_gentle_warm_up_after_airing_survives_a_restart(hass, radio):
    # Bath 27 Nov 18:07 and living room 28 Nov 10:14: a restart in the middle of the way back ended
    # it, and the room was chased at full power right after the cold air
    devices(hass)
    hass.states.async_set(SENSOR, "18.0")
    entry = await setup(hass)
    await service(hass, "set_temperature", temperature=21.0, hvac_mode="heat")
    climate = entry.runtime_data.climate
    now = dt_util.utcnow()
    climate._start_recovery(now)
    climate.async_write_ha_state()
    saved = hass.states.get(ENTITY)
    climate._aired = None  # what a restart forgets
    climate._restore(saved)
    assert climate.recovering
    assert climate._control_target(now + timedelta(minutes=30)) < 19.0


async def test_warm_day_blocks_heating_only_after_the_hold_time(hass, radio, freezer):
    devices(hass)
    await setup(hass)
    await service(hass, "set_hvac_mode", hvac_mode="heat")
    hass.states.async_set(OUTDOOR, "21")

    async def cycles(count):
        for _ in range(count):
            freezer.tick(timedelta(minutes=6))
            async_fire_time_changed(hass)
            await hass.async_block_till_done()
            hass.states.async_set(SENSOR, "21.0", force_update=True)

    await cycles(5)
    assert hass.states.get(ENTITY).attributes["blocked_by"] is None
    await cycles(2)
    state = hass.states.get(ENTITY)
    assert state.attributes["blocked_by"] == "outdoor"
    assert state.state == "heat"
    assert hass.states.get(WZ).state == "off"

    # Between the limits the block stays, below the lower limit it ends after the hold time
    hass.states.async_set(OUTDOOR, "18")
    await cycles(7)
    assert hass.states.get(ENTITY).attributes["blocked_by"] == "outdoor"
    hass.states.async_set(OUTDOOR, "16")
    await cycles(7)
    assert hass.states.get(ENTITY).attributes["blocked_by"] is None
    assert hass.states.get(WZ).state == "heat"


async def test_sensor_counts_as_silent_only_after_the_timeout(hass, radio, freezer):
    devices(hass)
    await setup(hass)
    await service(hass, "set_temperature", temperature=21.0, hvac_mode="heat")
    freezer.tick(timedelta(minutes=100))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert hass.states.get(ENTITY).attributes["sensor_stale"] is False
    # The same value reported again also counts as a sign of life
    hass.states.async_set(SENSOR, "21.0")
    freezer.tick(timedelta(minutes=100))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert hass.states.get(ENTITY).attributes["sensor_stale"] is False
    freezer.tick(timedelta(minutes=30))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert hass.states.get(ENTITY).attributes["sensor_stale"] is True


async def test_off_means_no_target_and_no_preset(hass, radio):
    devices(hass)
    await setup(hass)
    await service(hass, "set_preset_mode", preset_mode="eco")
    off = hass.states.get(ENTITY)
    assert (off.state, off.attributes["temperature"], off.attributes["preset_mode"]) == ("off", None, None)
    assert off.attributes["current_temperature"] is not None
    await service(hass, "set_hvac_mode", hvac_mode="heat")
    on = hass.states.get(ENTITY)
    assert (on.attributes["temperature"], on.attributes["preset_mode"]) == (19.0, "eco")


async def test_setup_wizard_stays_short(hass, radio):
    devices(hass)
    flow = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert flow["step_id"] == "user"

    bad = await hass.config_entries.flow.async_configure(flow["flow_id"], {"name": "Wohnbereich", "temperature_sensor": SENSOR})
    assert bad["errors"] == {"base": "no_device"}

    page = await hass.config_entries.flow.async_configure(flow["flow_id"], {"name": "Wohnbereich", "temperature_sensor": SENSOR, "heaters": [WZ, KU], "cooler": AC})
    assert page["step_id"] == "offsets"
    page = await hass.config_entries.flow.async_configure(flow["flow_id"], {"offset_1": -0.5, "kd_1": 0.8, "offset_2": 0.0, "kd_2": 0.4})
    assert page["step_id"] == "outdoor"
    page = await hass.config_entries.flow.async_configure(flow["flow_id"], {"outdoor_off_above": 20, "outdoor_on_below": 17})
    assert page["step_id"] == "presets"
    page = await hass.config_entries.flow.async_configure(flow["flow_id"], {"heating": {"heat_eco": 19}, "cooling": {}})
    assert page["step_id"] == "routines"
    done = await hass.config_entries.flow.async_configure(flow["flow_id"], {"messages": {}, "daily": {"wake_entity": "input_datetime.wecker"}, "way_home": {}})
    assert done["type"] is FlowResultType.CREATE_ENTRY
    assert done["title"] == "Wohnbereich"
    assert done["data"]["offsets"] == {WZ: -0.5, KU: 0.0}
    assert done["data"]["kd_heaters"] == {WZ: 0.8, KU: 0.4}
    assert done["data"]["heat_eco"] == 19
    await hass.async_block_till_done()
    assert hass.states.get(ENTITY).attributes["hvac_modes"][:3] == ["off", "heat", "cool"]


async def _page(hass, flow, step):
    return await hass.config_entries.options.async_configure(flow["flow_id"], {"next_step_id": step})


async def test_settings_menu_reaches_every_page_and_saves_at_the_end(hass, radio):
    devices(hass)
    entry = await setup(hass)
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    assert flow["type"] is FlowResultType.MENU
    assert flow["menu_options"] == ["devices", "outdoor", "presets", "regulation", "routines", "air", "valve_control", "lock", "valves", "summer", "save"]

    page = await _page(hass, flow, "regulation")
    page = await hass.config_entries.options.async_configure(flow["flow_id"], {"heating": {"kp": 0.4}, "learning": {"learn": True}, "cooling": {"reference_cool": "humidex"}, "timing": {}})
    assert page["type"] is FlowResultType.MENU
    page = await _page(hass, flow, "routines")
    page = await hass.config_entries.options.async_configure(flow["flow_id"], {"messages": {"notify_service": "notify.handy"}, "daily": {"wake_fallback": "07:15:00"}, "way_home": {}})
    page = await _page(hass, flow, "lock")
    bad = await hass.config_entries.options.async_configure(flow["flow_id"], {"lock_enabled": True, "lock_frost_on": 8, "lock_frost_off": 6})
    assert bad["errors"] == {"base": "frost_limits"}
    page = await hass.config_entries.options.async_configure(flow["flow_id"], {"lock_enabled": True})
    page = await _page(hass, flow, "valves")
    page = await hass.config_entries.options.async_configure(flow["flow_id"], {"hold_devices": True, "valve_1": "sensor.ventil"})
    page = await _page(hass, flow, "summer")
    page = await hass.config_entries.options.async_configure(flow["flow_id"], {"heat_guard": {}, "drying": {}, "cascade": {"cascade_fan": "fan.nacht"}, "cascade_fine": {}})
    done = await _page(hass, flow, "save")
    assert done["type"] is FlowResultType.CREATE_ENTRY
    assert done["data"]["kp"] == 0.4
    assert done["data"]["reference_cool"] == "humidex"
    assert done["data"]["lock_enabled"] is True
    assert done["data"]["hold_devices"] is True
    assert done["data"]["valves"] == {WZ: "sensor.ventil"}
    assert done["data"]["cascade_fan"] == "fan.nacht"


async def test_settings_can_empty_an_optional_field(hass, radio):
    devices(hass)
    entry = await setup(hass)
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    page = await _page(hass, flow, "devices")
    page = await hass.config_entries.options.async_configure(flow["flow_id"], {"temperature_sensor": SENSOR, "heaters": [KU]})
    assert page["type"] is FlowResultType.MENU
    assert "summer" not in page["menu_options"]
    page = await _page(hass, flow, "outdoor")
    page = await hass.config_entries.options.async_configure(flow["flow_id"], {"outdoor_off_above": 20, "outdoor_on_below": 17})
    done = await _page(hass, flow, "save")
    assert "cooler" not in done["data"]
    assert "outdoor_sensor" not in done["data"]
    assert "window_sensor" not in done["data"]


async def test_learning_measures_against_the_heater_that_closes_first(hass, radio):
    devices(hass)
    await setup(hass, learn=True)
    climate = hass.data["climate"].get_entity(ENTITY)
    await service(hass, "set_hvac_mode", hvac_mode="heat")
    with patch.object(climate._phase, "update", return_value=None) as update:
        climate._track_phase()
    assert update.call_args.args[2] == climate.active_target - 0.5


async def test_the_mode_alone_decides_between_heating_and_cooling(hass, radio):
    devices(hass)
    await setup(hass)
    assert hass.states.get(ENTITY).attributes["hvac_modes"][:3] == ["off", "heat", "cool"]
    await service(hass, "set_hvac_mode", hvac_mode="heat")
    radio.calls.clear()
    await service(hass, "set_hvac_mode", hvac_mode="cool")
    state = hass.states.get(ENTITY)
    assert state.state == "cool"
    assert radio.modes(WZ) == ["off"]
    assert radio.modes(KU) == ["off"]
    assert radio.modes(AC) == ["cool"]


async def test_each_mode_keeps_its_own_target_also_while_off(hass, radio):
    devices(hass)
    await setup(hass)
    await service(hass, "set_temperature", temperature=22.0, hvac_mode="heat")
    await service(hass, "set_temperature", temperature=25.0, hvac_mode="cool")
    await service(hass, "set_hvac_mode", hvac_mode="off")
    state = hass.states.get(ENTITY)
    assert state.attributes["profile"] == "cool"
    assert state.attributes["profiles"]["heat"]["target"] == 22.0
    assert state.attributes["profiles"]["cool"]["target"] == 25.0
    await service(hass, "turn_on")
    assert hass.states.get(ENTITY).state == "cool"
    await service(hass, "set_hvac_mode", hvac_mode="heat")
    assert hass.states.get(ENTITY).attributes["temperature"] == 22.0


async def test_preset_uses_the_value_of_the_mode(hass, radio):
    devices(hass)
    await setup(hass)
    await service(hass, "set_hvac_mode", hvac_mode="heat")
    await service(hass, "set_preset_mode", preset_mode="eco")
    assert hass.states.get(ENTITY).attributes["profiles"]["heat"]["target"] == 19.0
    await service(hass, "set_hvac_mode", hvac_mode="cool")
    assert "frost" not in hass.states.get(ENTITY).attributes["preset_modes"]
    await service(hass, "set_preset_mode", preset_mode="eco")
    assert hass.states.get(ENTITY).attributes["profiles"]["cool"]["target"] == 26.0


async def test_old_entries_lose_the_season(hass, radio):
    devices(hass)
    entry = MockConfigEntry(domain=DOMAIN, title="Wohnbereich", version=1, data={"temperature_sensor": SENSOR, "heaters": [WZ], "season_entity": "input_select.x"}, options={"winter_state": "Winter", "season_auto_on": True})
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.version == 3
    assert "season_entity" not in entry.data
    assert entry.options == {}


def _config_entities(hass, entry):
    registry = er.async_get(hass)
    return {e.translation_key or e.unique_id: e for e in er.async_entries_for_config_entry(registry, entry.entry_id) if e.entity_category is EntityCategory.CONFIG}


async def _set_number(hass, entry, key, value):
    entity = _config_entities(hass, entry)[key]
    await hass.services.async_call("number", "set_value", {"entity_id": entity.entity_id, "value": value}, blocking=True)
    await hass.async_block_till_done()


async def test_settings_are_entities_on_the_device_page(hass, radio):
    devices(hass)
    entry = await setup(hass)
    entities = _config_entities(hass, entry)
    assert {"heat_comfort", "cool_comfort", "outdoor_off_above", "heater_offset", "hold_devices"} <= set(entities)
    assert "wake_lead_min" not in entities  # nothing set up to wake for
    assert "lock_frost_on" not in entities
    assert entities["kp"].disabled_by is er.RegistryEntryDisabler.INTEGRATION
    assert entities["heat_comfort"].disabled_by is None
    assert hass.states.get(entities["heat_comfort"].entity_id).state == "21.0"
    assert er.async_get(hass).async_get(ENTITY).device_id == entities["heat_comfort"].device_id


async def test_a_locked_room_offers_nothing_about_its_heating(hass, radio):
    devices(hass)
    entry = await setup(hass, lock_enabled=True)
    entities = _config_entities(hass, entry)
    assert "heat_comfort" not in entities
    assert "kp" not in entities
    assert "heater_offset" not in entities
    assert "hold_devices" not in entities
    assert "cool_comfort" in entities


async def test_the_heating_lock_is_a_switch_on_the_device_page(hass, radio):
    devices(hass)
    entry = await setup(hass, lock_enabled=True)
    switch = _config_entities(hass, entry)["lock_enabled"].entity_id
    assert hass.states.get(switch).state == "on"
    assert hass.states.get(ENTITY).attributes["heat_lock"] is True
    await hass.services.async_call("switch", "turn_off", {"entity_id": switch}, blocking=True)
    await hass.async_block_till_done()
    assert entry.options["lock_enabled"] is False
    assert hass.states.get(ENTITY).attributes["heat_lock"] is False
    assert "heat_comfort" in _config_entities(hass, entry)


async def test_a_changed_setting_applies_without_a_new_setup(hass, radio):
    devices(hass)
    entry = await setup(hass)
    await service(hass, "set_hvac_mode", hvac_mode="heat")
    climate = hass.data["climate"].get_entity(ENTITY)
    climate._devices[0].regulator.integral = 3.5
    assert hass.states.get(ENTITY).attributes["preset_mode"] == "comfort"

    await _set_number(hass, entry, "heat_comfort", 22.5)
    assert entry.options["heat_comfort"] == 22.5
    assert hass.data["climate"].get_entity(ENTITY) is climate
    assert climate._devices[0].regulator.integral == pytest.approx(3.5, abs=0.01)
    assert hass.states.get(ENTITY).attributes["temperature"] == 22.5
    assert hass.states.get(ENTITY).attributes["presets"]["heat_comfort"] == 22.5


async def test_a_radiator_offset_reaches_the_regulation(hass, radio):
    devices(hass)
    entry = await setup(hass)
    registry = er.async_get(hass)
    entity = registry.async_get_entity_id("number", DOMAIN, f"{entry.entry_id}_heater_offset_{KU}")
    await hass.services.async_call("number", "set_value", {"entity_id": entity, "value": 1.5}, blocking=True)
    await hass.async_block_till_done()
    assert entry.options["offsets"][KU] == 1.5
    assert entry.options["offsets"][WZ] == -0.5
    climate = hass.data["climate"].get_entity(ENTITY)
    assert [d.offset for d in climate._devices if d.entity_id == KU] == [1.5]


async def test_limits_have_to_stay_in_order(hass, radio):
    devices(hass)
    entry = await setup(hass)
    with pytest.raises(ServiceValidationError):
        await _set_number(hass, entry, "outdoor_on_below", 25)
    assert "outdoor_on_below" not in entry.options


async def test_a_setting_that_needs_it_sets_the_thermostat_up_again(hass, radio):
    devices(hass)
    entry = await setup(hass)
    climate = hass.data["climate"].get_entity(ENTITY)
    registry = er.async_get(hass)
    registry.async_update_entity(_config_entities(hass, entry)["period_min"].entity_id, disabled_by=None)
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    climate = hass.data["climate"].get_entity(ENTITY)
    await _set_number(hass, entry, "period_min", 10)
    assert hass.data["climate"].get_entity(ENTITY) is not climate
    assert hass.data["climate"].get_entity(ENTITY).conf["period_min"] == 10


async def test_comfort_values_and_diagnosis_are_sensors(hass, radio):
    devices(hass)
    hass.states.async_set("sensor.feuchte", "50")
    entry = await setup(hass, humidity_sensor="sensor.feuchte")
    registry = er.async_get(hass)
    humidex = registry.async_get_entity_id("sensor", DOMAIN, f"{entry.entry_id}_dew_point")
    assert registry.async_get(humidex).entity_category is None
    assert float(hass.states.get(humidex).state) == hass.states.get(ENTITY).attributes["dew_point"]
    blocked = registry.async_get_entity_id("sensor", DOMAIN, f"{entry.entry_id}_blocked_by")
    assert registry.async_get(blocked).entity_category is EntityCategory.DIAGNOSTIC
    assert hass.states.get(blocked).state == "none"
    command = registry.async_get_entity_id("sensor", DOMAIN, f"{entry.entry_id}_device_command_{WZ}")
    await service(hass, "set_hvac_mode", hvac_mode="heat")
    assert hass.states.get(command).state != "unknown"


async def test_routine_switch_and_service_stay_the_same(hass, radio):
    devices(hass)
    hass.states.async_set("input_boolean.schlaf", "off")
    entry = await setup(hass, sleep_entity="input_boolean.schlaf")
    switch = er.async_get(hass).async_get_entity_id("switch", DOMAIN, f"{entry.entry_id}_routine_sleep")
    assert hass.states.get(switch).state == "on"
    await hass.services.async_call("switch", "turn_off", {"entity_id": switch}, blocking=True)
    await hass.async_block_till_done()
    assert hass.states.get(ENTITY).attributes["routines_off"] == ["sleep"]
    await hass.services.async_call(DOMAIN, "set_routine", {"entity_id": ENTITY, "routine": "sleep", "enabled": True}, blocking=True)
    await hass.async_block_till_done()
    assert hass.states.get(switch).state == "on"


async def test_what_no_longer_applies_leaves_the_device_page(hass, radio):
    devices(hass)
    entry = await setup(hass)
    assert "outdoor_off_above" in _config_entities(hass, entry)
    data = {k: v for k, v in entry.data.items() if k != "outdoor_sensor"}
    hass.config_entries.async_update_entry(entry, data=data)
    await hass.async_block_till_done()
    assert "outdoor_off_above" not in _config_entities(hass, entry)


async def test_heating_uses_the_radiators_unless_chosen_otherwise(hass, radio):
    devices(hass)
    await setup(hass)
    await service(hass, "set_hvac_mode", hvac_mode="heat")
    assert radio.setpoints(WZ)
    assert radio.modes(AC) == []
    assert radio.setpoints(AC) == []


async def test_heating_with_the_air_conditioner_only(hass, radio):
    devices(hass)
    await setup(hass, heat_source="air_conditioner")
    await service(hass, "set_hvac_mode", hvac_mode="heat")
    assert radio.modes(AC)[-1] == "heat"
    assert radio.setpoints(AC)
    assert radio.setpoints(WZ) == []
    assert hass.states.get(WZ).state == "off"
    # Too cold in the room: the air conditioner gets a raised setpoint like a radiator would
    assert radio.setpoints(AC)[-1] >= hass.states.get(ENTITY).attributes["temperature"] - 0.5


async def test_heating_with_both_and_cooling_is_not_affected(hass, radio):
    devices(hass)
    await setup(hass, heat_source="both")
    await service(hass, "set_hvac_mode", hvac_mode="heat")
    assert radio.setpoints(WZ)
    assert radio.modes(AC)[-1] == "heat"
    radio.calls.clear()
    await service(hass, "set_hvac_mode", hvac_mode="cool")
    assert radio.modes(AC)[-1] == "cool"
    assert radio.setpoints(WZ) == []
    assert hass.states.get(WZ).state == "off"


async def test_an_air_conditioner_that_cannot_heat_leaves_it_to_the_radiators(hass, radio):
    devices(hass)
    hass.states.async_set(AC, "off", {"hvac_modes": ["off", "cool"], "min_temp": 16, "max_temp": 30})
    await setup(hass, heat_source="air_conditioner")
    await service(hass, "set_hvac_mode", hvac_mode="heat")
    assert radio.setpoints(WZ)
    assert radio.modes(AC) == []


async def test_the_heat_source_can_be_changed_while_heating(hass, radio):
    devices(hass)
    entry = await setup(hass)
    await service(hass, "set_hvac_mode", hvac_mode="heat")
    assert radio.modes(AC) == []
    select = _config_entities(hass, entry)["heat_source"].entity_id
    assert hass.states.get(select).state == "radiators"
    await hass.services.async_call("select", "select_option", {"entity_id": select, "option": "both"}, blocking=True)
    await hass.async_block_till_done()
    assert radio.modes(AC)[-1] == "heat"


async def _touch(hass, entity, state, **attributes):
    """Somebody turns the device by hand."""
    hass.states.async_set(entity, state, {**hass.states.get(entity).attributes, **attributes})
    await hass.async_block_till_done()


async def test_devices_are_left_alone_unless_they_are_held(hass, radio, freezer):
    devices(hass)
    await setup(hass)
    await service(hass, "set_hvac_mode", hvac_mode="heat")
    freezer.tick(120)
    radio.calls.clear()
    await _touch(hass, WZ, "heat", temperature=28)
    assert radio.setpoints(WZ) == []


async def test_a_held_device_is_set_back_at_once(hass, radio, freezer):
    devices(hass)
    await setup(hass, hold_devices=True)
    await service(hass, "set_hvac_mode", hvac_mode="heat")
    command = hass.data["climate"].get_entity(ENTITY)._devices[0].command
    hass.states.async_set(WZ, "heat", {**hass.states.get(WZ).attributes, "temperature": command})
    freezer.tick(120)
    await hass.async_block_till_done()
    radio.calls.clear()

    await _touch(hass, WZ, "heat", temperature=28)
    assert radio.setpoints(WZ)
    assert radio.setpoints(WZ)[-1] != 28


async def test_our_own_echo_is_not_a_change_by_hand(hass, radio, freezer):
    devices(hass)
    await setup(hass, hold_devices=True)
    await service(hass, "set_hvac_mode", hvac_mode="heat")
    climate = hass.data["climate"].get_entity(ENTITY)
    command = climate._devices[0].command
    radio.calls.clear()
    # The old value comes in late, then the value we sent, rounded by the device
    await _touch(hass, WZ, "heat", temperature=19)
    assert radio.setpoints(WZ) == []
    freezer.tick(120)
    await _touch(hass, WZ, "heat", temperature=command + 0.2, target_temp_step=0.5)
    assert radio.setpoints(WZ) == []


async def test_turning_a_knob_on_is_set_back_too_without_flooding_the_radio(hass, radio, freezer):
    devices(hass)
    await setup(hass, hold_devices=True)
    await service(hass, "set_hvac_mode", hvac_mode="heat")
    freezer.tick(120)
    radio.calls.clear()
    await _touch(hass, WZ, "heat", temperature=26)
    assert len(radio.setpoints(WZ)) == 1

    # The next steps come right behind the correction: nothing goes out yet, nothing gets lost either
    await _touch(hass, WZ, "heat", temperature=27)
    await _touch(hass, WZ, "heat", temperature=28)
    assert len(radio.setpoints(WZ)) == 1
    freezer.tick(31)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert len(radio.setpoints(WZ)) == 2


async def _ai_flow(hass, entry, answer):
    async def _generate(call):
        _ai_flow.call = call
        return {"data": answer, "conversation_id": "x"}

    hass.services.async_register("ai_task", "generate_data", _generate, supports_response=SupportsResponse.ONLY)
    hass.states.async_set("ai_task.helper", "unknown")
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    assert flow["menu_options"][0] == "ai"
    await _page(hass, flow, "ai")
    return flow, await hass.config_entries.options.async_configure(flow["flow_id"], {"ai_entity": "ai_task.helper", "wish": "warm"})


async def test_ai_suggestions_only_fill_a_form(hass, radio):
    devices(hass)
    hass.states.async_set("sensor.wz_temp", "21", {"device_class": "temperature", "friendly_name": "Wohnzimmer"})
    hass.states.async_set("sensor.wz_feucht", "50", {"device_class": "humidity"})
    entry = await setup(hass)
    answer = {"reason": "Passt zum Raum.", "temperature_sensor": "sensor.wz_temp", "cooler": "sensor.wz_feucht", "humidity_sensor": "sensor.erfunden", "heat_comfort": 21.5, "heat_eco": 99, "kp": 5}
    flow, page = await _ai_flow(hass, entry, answer)
    assert page["step_id"] == "ai_review"
    assert page["description_placeholders"]["reason"] == "Passt zum Raum."
    shown = {str(key): key.description["suggested_value"] for key in page["data_schema"].schema}
    assert shown == {"temperature_sensor": "sensor.wz_temp", "heat_comfort": 21.5}
    sent = _ai_flow.call.data["instructions"]
    assert "sensor.wz_temp" in sent and '"21"' not in sent
    assert entry.options == {}

    page = await hass.config_entries.options.async_configure(flow["flow_id"], {"temperature_sensor": "sensor.wz_temp"})
    assert page["type"] is FlowResultType.MENU
    assert entry.options == {}
    done = await _page(hass, flow, "save")
    assert done["data"]["temperature_sensor"] == "sensor.wz_temp"
    assert "heat_comfort" not in done["data"]


async def test_ai_without_anything_usable_stays_on_the_page(hass, radio):
    devices(hass)
    entry = await setup(hass)
    _flow, page = await _ai_flow(hass, entry, {"reason": "?", "temperature_sensor": "sensor.erfunden"})
    assert page["step_id"] == "ai"
    assert page["errors"] == {"base": "ai_empty"}


def test_ai_structure_uses_valid_selectors():
    from custom_components.thermgenie.ai import structure

    for field in structure().values():
        assert selector.selector(field["selector"])


async def test_the_card_learns_what_the_room_is_regulated_on(hass, radio):
    devices(hass)
    await setup(hass, humidity_sensor=SENSOR, reference_heat="comfort", reference_cool="humidex")
    await service(hass, "set_hvac_mode", hvac_mode="heat")
    assert hass.states.get(ENTITY).attributes["reference"] == "comfort"
    await service(hass, "set_hvac_mode", hvac_mode="cool")
    assert hass.states.get(ENTITY).attributes["reference"] == "humidex"


async def test_a_room_too_warm_shuts_the_radiator_until_it_is_back_at_the_target(hass, radio):
    devices(hass)
    hass.states.async_set(SENSOR, "21.0")
    entry = await setup(hass)
    await service(hass, "set_temperature", temperature=21.0, hvac_mode="heat")
    for temperature, shut in ((21.1, False), (21.2, True), (21.1, True), (21.0, False), (21.1, False)):
        hass.states.async_set(SENSOR, str(temperature))
        await entry.runtime_data.climate._async_regulate()
        assert (radio.setpoints(WZ)[-1] == 4.5) is shut, temperature


async def test_a_shut_radiator_saves_up_no_negative_sum(hass, radio):
    devices(hass)
    hass.states.async_set(SENSOR, "21.0")
    entry = await setup(hass)
    await service(hass, "set_temperature", temperature=21.0, hvac_mode="heat")
    climate = entry.runtime_data.climate
    device = next(d for d in climate._devices if d.entity_id == WZ)
    device.regulator.integral = -2.0
    hass.states.async_set(SENSOR, "22.5")
    for _ in range(20):
        device.last_run = None
        await climate._async_regulate()
    assert radio.setpoints(WZ)[-1] == 4.5
    assert device.regulator.integral == pytest.approx(-2.0)


async def test_a_shut_radiator_still_lets_a_positive_sum_shrink(hass, radio):
    devices(hass)
    hass.states.async_set(SENSOR, "21.0")
    entry = await setup(hass)
    await service(hass, "set_temperature", temperature=21.0, hvac_mode="heat")
    climate = entry.runtime_data.climate
    device = next(d for d in climate._devices if d.entity_id == WZ)
    device.regulator.integral = 6.0
    hass.states.async_set(SENSOR, "22.5")
    for _ in range(20):
        device.last_run = None
        await climate._async_regulate()
    assert 0.0 <= device.regulator.integral < 1.0

async def test_shutting_also_outweighs_the_shift_to_the_device_sensor(hass, radio):
    devices(hass)
    hass.states.async_set(WZ, "heat", {"hvac_modes": ["off", "heat"], "min_temp": 4.5, "max_temp": 30.5, "current_temperature": 26.0})
    hass.states.async_set(SENSOR, "21.0")
    entry = await setup(hass, use_device_temp=True)
    await service(hass, "set_temperature", temperature=21.0, hvac_mode="heat")
    assert radio.setpoints(WZ)[-1] > 21.0
    hass.states.async_set(SENSOR, "22.4")
    await entry.runtime_data.climate._async_regulate()
    assert radio.setpoints(WZ)[-1] == 4.5


async def test_a_lower_target_forgets_what_was_saved_up_for_the_higher_one(hass, radio):
    devices(hass)
    hass.states.async_set(SENSOR, "20.0")
    entry = await setup(hass)
    await service(hass, "set_temperature", temperature=23.0, hvac_mode="heat")
    climate = entry.runtime_data.climate
    device = next(d for d in climate._devices if d.entity_id == WZ)
    device.regulator.integral = 10.0
    await service(hass, "set_temperature", temperature=24.0)
    assert device.regulator.integral > 9
    await service(hass, "set_temperature", temperature=19.0)
    assert device.regulator.integral <= 0


async def test_a_lower_target_keeps_a_negative_sum(hass, radio):
    devices(hass)
    hass.states.async_set(SENSOR, "20.0")
    entry = await setup(hass)
    await service(hass, "set_temperature", temperature=23.0, hvac_mode="heat")
    device = next(d for d in entry.runtime_data.climate._devices if d.entity_id == WZ)
    device.regulator.integral = -8.0
    await service(hass, "set_temperature", temperature=21.0)
    assert device.regulator.integral < 0


OPEN_WZ = "number.wz_valve_opening_degree"
CLOSE_WZ = "number.wz_valve_closing_degree"


def valves(hass):
    hass.states.async_set(OPEN_WZ, "100")
    hass.states.async_set(CLOSE_WZ, "100")


async def test_valve_control_drives_the_valve_and_keeps_the_setpoint_as_fallback(hass, radio):
    devices(hass)
    valves(hass)
    hass.states.async_set(SENSOR, "19.0")
    await setup(hass, valve_control={WZ: OPEN_WZ})
    await service(hass, "set_temperature", temperature=21.0, hvac_mode="heat")
    opening = radio.numbers(OPEN_WZ)[-1]
    assert opening > 0
    assert radio.numbers(CLOSE_WZ)[-1] == 100 - opening
    assert radio.setpoints(WZ)[-1] == 20.5  # the plain target with its offset, no regulator shift
    assert radio.setpoints(KU)[-1] > 21.0  # the other radiator keeps the setpoint mode
    status = hass.states.get(ENTITY).attributes["valve_control"]
    assert (status["valve"], status["control"]) == (opening, "pi")
    assert hass.states.get("sensor.wohnbereich_valve_opening").state == str(opening)


async def test_a_valve_opened_by_the_valve_control_heats_whatever_the_device_reports(hass, radio):
    """A TRVZB driven by its opening degree reported idle with the valve wide open (bath, Dec 17, 2026)."""
    devices(hass)
    valves(hass)
    hass.states.async_set(SENSOR, "19.0")
    await setup(hass, valve_control={WZ: OPEN_WZ})
    for heater in (WZ, KU):
        hass.states.async_set(heater, "heat", {**hass.states.get(heater).attributes, "hvac_action": "idle"})
    await service(hass, "set_temperature", temperature=21.0, hvac_mode="heat")
    assert radio.numbers(OPEN_WZ)[-1] > 0
    assert hass.states.get(ENTITY).attributes["hvac_action"] == "heating"


async def test_valve_control_keeps_the_bursts_of_a_strong_radiator_small(hass, radio):
    devices(hass)
    valves(hass)
    hass.states.async_set(SENSOR, "16.0")
    await setup(hass, valve_control={WZ: OPEN_WZ}, valve_max=25.0)
    await service(hass, "set_temperature", temperature=21.0, hvac_mode="heat")
    opening = radio.numbers(OPEN_WZ)[-1]
    assert 0 < opening <= 25
    assert hass.states.get("number.wohnbereich_direct_drive_largest_valve_opening").state == "25.0"


async def test_the_room_model_learns_from_what_the_valve_reports_not_from_what_was_sent(hass, radio):
    devices(hass)
    valves(hass)
    hass.states.async_set(SENSOR, "19.0")
    entry = await setup(hass, valve_control={WZ: OPEN_WZ})
    await service(hass, "set_temperature", temperature=21.0, hvac_mode="heat")
    climate = entry.runtime_data.climate
    assert climate._planner.last_valve > 5.0
    seen = []
    with patch.object(type(climate.runtime.model), "observe", lambda self, now, room, outdoor, valve, *args: seen.append(valve)):
        hass.states.async_set(OPEN_WZ, "5")  # the radio lost the command, the valve stayed where it was
        climate._track_valves()
        hass.states.async_set(OPEN_WZ, "unavailable")  # nobody knows what it does: nothing to learn
        climate._track_valves()
    assert seen == [5.0]


async def test_a_valve_out_of_reach_does_not_wind_up_the_plan(hass, radio):
    # Bath 3 Dec 01:31-05:25: Zigbee2MQTT lost the valve, the plan went on from 15 to 80 %, its
    # correction and the PI sum grew for four hours with nothing reaching the radiator, and when the
    # valve came back it opened wide on what had piled up
    devices(hass)
    valves(hass)
    hass.states.async_set(SENSOR, "19.0")
    entry = await setup(hass, valve_control={WZ: OPEN_WZ})
    await service(hass, "set_temperature", temperature=21.0, hvac_mode="heat")
    climate = entry.runtime_data.climate
    planner = climate._planner
    kept = planner.last_valve
    plans = []
    original = type(planner).plan
    with patch.object(type(planner), "plan", lambda self, *args, **kw: plans.append(args) or original(self, *args, **kw)):
        hass.states.async_set(OPEN_WZ, "unavailable")
        await climate.async_regulate_now()
        assert plans == []
        assert planner.last_valve == kept and planner.last_time is None
        hass.states.async_set(OPEN_WZ, str(kept))  # back: the plan goes on from where the valve is
        await climate.async_regulate_now()
        assert len(plans) == 1


async def test_valve_control_closes_the_valve_when_off_or_the_window_opens(hass, radio):
    devices(hass)
    valves(hass)
    hass.states.async_set(SENSOR, "19.0")
    await setup(hass, valve_control={WZ: OPEN_WZ})
    await service(hass, "set_temperature", temperature=21.0, hvac_mode="heat")
    await service(hass, "set_hvac_mode", hvac_mode="off")
    assert (radio.numbers(OPEN_WZ)[-1], radio.numbers(CLOSE_WZ)[-1]) == (0.0, 100.0)


async def test_valve_control_hands_the_valve_back_when_the_sensor_is_gone(hass, radio, freezer):
    devices(hass)
    valves(hass)
    hass.states.async_set(SENSOR, "19.0")
    await setup(hass, valve_control={WZ: OPEN_WZ})
    await service(hass, "set_temperature", temperature=21.0, hvac_mode="heat")
    hass.states.async_set(SENSOR, "unavailable")
    await _later(hass, freezer, 16)
    await service(hass, "set_temperature", temperature=21.5)
    assert (radio.numbers(OPEN_WZ)[-1], radio.numbers(CLOSE_WZ)[-1]) == (100.0, 100.0)
    assert radio.setpoints(WZ)[-1] == 21.0


async def test_a_valve_handed_back_stays_within_its_largest_opening(hass, radio, freezer):
    # Bedroom: a radiator far too strong for the room, held at 30 %. With the sensor gone for 18 hours
    # on 3 Dec the device got the valve at 100 %.
    devices(hass)
    valves(hass)
    hass.states.async_set(SENSOR, "19.0")
    await setup(hass, valve_control={WZ: OPEN_WZ}, valve_max=30.0)
    await service(hass, "set_temperature", temperature=21.0, hvac_mode="heat")
    hass.states.async_set(SENSOR, "unavailable")
    await _later(hass, freezer, 16)
    assert hass.states.get(ENTITY).attributes["sensor_stale"] is True
    assert (radio.numbers(OPEN_WZ)[-1], radio.numbers(CLOSE_WZ)[-1]) == (30.0, 100.0)
    assert max(radio.numbers(OPEN_WZ)) <= 30.0


async def test_one_failing_step_does_not_stop_the_round(hass, radio, freezer):
    # An error of our own ended the round where it happened, every round again: the valves behind it
    # got no command, nothing was learned and only the log knew
    devices(hass)
    valves(hass)
    hass.states.async_set(SENSOR, "19.0")
    entry = await setup(hass, valve_control={WZ: OPEN_WZ})
    await service(hass, "set_temperature", temperature=21.0, hvac_mode="heat")
    climate = entry.runtime_data.climate
    original = ThermGenieClimate._wanted

    def _broken(self, device, *args):
        if device.entity_id == KU:
            raise RuntimeError("bug")
        return original(self, device, *args)

    radio.calls.clear()
    with patch.object(ThermGenieClimate, "_wanted", _broken), patch.object(type(climate.routines), "async_cycle", side_effect=RuntimeError("bug")), patch.object(ThermGenieClimate, "_track_valves") as learned:
        await service(hass, "set_temperature", temperature=22.0)
        assert radio.setpoints(WZ) != [] and radio.setpoints(KU) == []  # the other radiator still gets its command
        assert radio.numbers(OPEN_WZ) != []  # and the valve behind it too
        await _later(hass, freezer, 6)
        assert learned.called  # the steps after the broken one still run
        assert {"kind": "internal"} in hass.states.get(ENTITY).attributes["faults"]
        assert hass.states.get("binary_sensor.wohnbereich_fault").state == "on"
    await _later(hass, freezer, 6)
    assert hass.states.get(ENTITY).attributes["faults"] == []
    assert radio.setpoints(KU) != []  # the radiator left out gets its command again


async def test_valve_control_settings_find_the_valve_of_the_device(hass, radio):
    registry = er.async_get(hass)
    device_registry = dr.async_get(hass)
    config = MockConfigEntry(domain="mqtt")
    config.add_to_hass(hass)
    trv = device_registry.async_get_or_create(config_entry_id=config.entry_id, identifiers={("mqtt", "trv")})
    registry.async_get_or_create("climate", "mqtt", "wz", suggested_object_id="wz", device_id=trv.id)
    registry.async_get_or_create("number", "mqtt", "wz_open", suggested_object_id="wz_valve_opening_degree", device_id=trv.id)
    devices(hass)
    valves(hass)
    entry = await setup(hass)
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    page = await _page(hass, flow, "valve_control")
    assert page["step_id"] == "valve_control"
    assert OPEN_WZ in page["description_placeholders"]["found"]
    page = await hass.config_entries.options.async_configure(flow["flow_id"], {"opening_1": OPEN_WZ})
    done = await _page(hass, flow, "save")
    assert done["data"]["valve_control"] == {WZ: OPEN_WZ}


async def test_wellbeing_follows_the_feeling_and_hides_nothing_from_the_switch(hass, radio):
    devices(hass)
    hass.states.async_set(SENSOR, "21.0")
    await setup(hass)
    await service(hass, "set_temperature", temperature=21.0, hvac_mode="heat")
    await hass.services.async_call("thermgenie", "set_wellbeing", {"entity_id": ENTITY, "enabled": True}, blocking=True)
    await hass.async_block_till_done()
    state = hass.states.get(ENTITY)
    assert state.attributes["wellbeing"] is True
    assert state.attributes["temperature"] == 21.0  # switching on does not jump
    assert hass.states.get("switch.wohnbereich_thermal_wellbeing").state == "on"
    await hass.services.async_call("thermgenie", "feel", {"entity_id": ENTITY, "feeling": "cold"}, blocking=True)
    await hass.async_block_till_done()
    state = hass.states.get(ENTITY)
    assert state.attributes["temperature"] == 22.0
    assert state.attributes["tendency"] == "warming"
    assert hass.states.get("sensor.wohnbereich_tendency").state == "warming"
    assert hass.states.get("sensor.wohnbereich_feeling").state == "cold"
    # Back to the thermostat: the setpoint starts where Thermal Wellbeing held the room
    await hass.services.async_call("switch", "turn_off", {"entity_id": "switch.wohnbereich_thermal_wellbeing"}, blocking=True)
    await hass.async_block_till_done()
    state = hass.states.get(ENTITY)
    assert state.attributes["wellbeing"] is False
    assert state.attributes["temperature"] == 22.0


async def test_a_bit_cool_starts_the_heating_even_when_the_room_sits_between_two_steps(hass, radio):
    devices(hass)
    hass.states.async_set(SENSOR, "21.2")
    await setup(hass)
    await service(hass, "set_temperature", temperature=21.0, hvac_mode="heat")
    await hass.services.async_call("thermgenie", "set_wellbeing", {"entity_id": ENTITY, "enabled": True}, blocking=True)
    await hass.async_block_till_done()
    await hass.services.async_call("thermgenie", "feel", {"entity_id": ENTITY, "feeling": "cool"}, blocking=True)
    await hass.async_block_till_done()
    state = hass.states.get(ENTITY)
    assert state.attributes["temperature"] == 22.0
    assert state.attributes["tendency"] == "warming"  # not "holding": something has to happen
    assert hass.states.get("sensor.wohnbereich_tendency").state == "warming"


async def test_wellbeing_takes_warmer_and_cooler_from_a_voice_assistant_as_a_feeling(hass, radio):
    devices(hass)
    hass.states.async_set(SENSOR, "21.0")
    await setup(hass)
    await service(hass, "set_temperature", temperature=21.0, hvac_mode="heat")
    await hass.services.async_call("thermgenie", "set_wellbeing", {"entity_id": ENTITY, "enabled": True}, blocking=True)
    await hass.async_block_till_done()
    await service(hass, "set_temperature", temperature=22.0)  # "Alexa, Wohnbereich wärmer"
    assert hass.states.get("sensor.wohnbereich_feeling").state == "cool"
    assert hass.states.get(ENTITY).attributes["temperature"] == 21.5
    await service(hass, "set_temperature", temperature=19.5)  # two steps down
    assert hass.states.get("sensor.wohnbereich_feeling").state == "hot"


async def test_wellbeing_asks_by_push_and_takes_the_answer(hass, radio):
    devices(hass)
    pushes = []

    async def _push(call: ServiceCall):
        pushes.append(call.data)

    hass.services.async_register("notify", "phone", _push)
    entry = await setup(hass, notify_service="notify.phone")
    await service(hass, "set_temperature", temperature=21.0, hvac_mode="heat")
    await hass.services.async_call("thermgenie", "set_wellbeing", {"entity_id": ENTITY, "enabled": True}, blocking=True)
    await hass.services.async_call("thermgenie", "feel", {"entity_id": ENTITY, "feeling": "cool"}, blocking=True)
    await hass.async_block_till_done()
    hass.states.async_set(SENSOR, "21.5")
    climate = entry.runtime_data.climate
    start = dt_util.utcnow()
    for minutes in (10, 80, 150):
        with patch("homeassistant.util.dt.utcnow", return_value=start + timedelta(minutes=minutes)):
            await climate._async_ask_feeling()
    assert len(pushes) == 1
    actions = pushes[0]["data"]["actions"]
    assert len(actions) == 5
    assert "21" not in pushes[0]["message"]  # never a number
    hass.bus.async_fire("mobile_app_notification_action", {"action": actions[0]["action"]})
    await hass.async_block_till_done()
    assert hass.states.get("sensor.wohnbereich_feeling").state == "cold"


async def test_the_face_goes_neutral_when_the_radiators_cannot_do_more(hass, radio):
    devices(hass)
    entry = await setup(hass)
    await service(hass, "set_temperature", temperature=21.0, hvac_mode="heat")
    await hass.services.async_call("thermgenie", "set_wellbeing", {"entity_id": ENTITY, "enabled": True}, blocking=True)
    hass.states.async_set(SENSOR, "22.5")  # warmed by the sun, the radiators are shut
    await hass.services.async_call("thermgenie", "feel", {"entity_id": ENTITY, "feeling": "warm"}, blocking=True)
    await hass.async_block_till_done()
    for heater in (WZ, KU):
        hass.states.async_set(heater, "heat", {**hass.states.get(heater).attributes, "hvac_action": "idle"})
    await hass.async_block_till_done()
    assert hass.states.get(ENTITY).attributes["feel"]["showing"] == "warm"
    climate = entry.runtime_data.climate
    assert climate.tendency == "cooling"
    with patch("homeassistant.util.dt.utcnow", return_value=dt_util.utcnow() + timedelta(minutes=20)):
        await climate._async_ask_feeling()
    await hass.async_block_till_done()
    assert hass.states.get(ENTITY).attributes["feel"]["showing"] is None


async def test_wellbeing_takes_a_turn_of_the_knob_as_an_answer(hass, radio):
    devices(hass)
    await setup(hass)
    await service(hass, "set_temperature", temperature=21.0, hvac_mode="heat")
    await hass.services.async_call("thermgenie", "set_wellbeing", {"entity_id": ENTITY, "enabled": True}, blocking=True)
    await hass.async_block_till_done()
    later = dt_util.utcnow() + timedelta(minutes=2)
    with patch("homeassistant.util.dt.utcnow", return_value=later):
        old = hass.states.get(WZ)
        command = hass.states.get(ENTITY).attributes["devices"][WZ]["command"]
        hass.states.async_set(WZ, "heat", {**old.attributes, "temperature": command})
        await hass.async_block_till_done()
        # Turned up by hand, two steps
        hass.states.async_set(WZ, "heat", {**old.attributes, "temperature": command + 0.5})
        await hass.async_block_till_done()
        hass.states.async_set(WZ, "heat", {**old.attributes, "temperature": command + 1.0})
        await hass.async_block_till_done()
    assert hass.states.get("sensor.wohnbereich_feeling").state != "cool"  # waits until the turning stops
    async_fire_time_changed(hass, later + timedelta(seconds=10))
    await hass.async_block_till_done()
    assert hass.states.get("sensor.wohnbereich_feeling").state == "cool"
    assert hass.states.get(ENTITY).attributes["temperature"] > 21.0


async def test_the_knob_is_locked_in_the_thermostat_mode_and_free_in_wellbeing(hass, radio):
    registry = er.async_get(hass)
    device_registry = dr.async_get(hass)
    config = MockConfigEntry(domain="mqtt")
    config.add_to_hass(hass)
    trv = device_registry.async_get_or_create(config_entry_id=config.entry_id, identifiers={("mqtt", "trv")})
    registry.async_get_or_create("climate", "mqtt", "wz", suggested_object_id="wz", device_id=trv.id)
    registry.async_get_or_create("switch", "mqtt", "wz_lock", suggested_object_id="wz_child_lock", device_id=trv.id)
    switched = []

    async def _switch(call: ServiceCall):
        switched.append((call.service, call.data["entity_id"]))
        hass.states.async_set("switch.wz_child_lock", "on" if call.service == "turn_on" else "off")

    hass.states.async_set("switch.wz_child_lock", "off")
    devices(hass)
    await setup(hass)
    # The switch platform of the integration brings the real services, the lock switch is a stand-in
    hass.services.async_register("switch", "turn_on", _switch)
    hass.services.async_register("switch", "turn_off", _switch)
    await service(hass, "set_temperature", temperature=21.0, hvac_mode="heat")
    assert hass.states.get("switch.wz_child_lock").state == "on"
    await hass.services.async_call("thermgenie", "set_wellbeing", {"entity_id": ENTITY, "enabled": True}, blocking=True)
    await hass.async_block_till_done()
    assert switched[-1] == ("turn_off", "switch.wz_child_lock"), switched
    assert hass.states.get("switch.wz_child_lock").state == "off"


async def test_safety_net_gives_the_valve_the_room_temperature_and_a_setpoint_above_the_target(hass, radio, freezer):
    registry = er.async_get(hass)
    device_registry = dr.async_get(hass)
    config = MockConfigEntry(domain="mqtt")
    config.add_to_hass(hass)
    trv = device_registry.async_get_or_create(config_entry_id=config.entry_id, identifiers={("mqtt", "trv")})
    registry.async_get_or_create("climate", "mqtt", "wz", suggested_object_id="wz", device_id=trv.id)
    registry.async_get_or_create("number", "mqtt", "wz_open", suggested_object_id="wz_valve_opening_degree", device_id=trv.id)
    registry.async_get_or_create("number", "mqtt", "wz_ext", suggested_object_id="wz_external_temperature_input", device_id=trv.id)
    registry.async_get_or_create("select", "mqtt", "wz_src", suggested_object_id="wz_temperature_sensor_select", device_id=trv.id)
    devices(hass)
    valves(hass)
    hass.states.async_set("number.wz_external_temperature_input", "0")
    hass.states.async_set("select.wz_temperature_sensor_select", "local_temperature")
    hass.states.async_set(SENSOR, "19.04")
    await setup(hass, valve_control={WZ: OPEN_WZ})
    chosen = []

    async def _select(call: ServiceCall):
        chosen.append(call.data["option"])
        hass.states.async_set("select.wz_temperature_sensor_select", call.data["option"])

    hass.services.async_register("select", "select_option", _select)
    await service(hass, "set_temperature", temperature=21.0, hvac_mode="heat")
    assert radio.numbers("number.wz_external_temperature_input")[-1] == 19.0
    assert chosen == ["remote_temperature"]
    opening = radio.numbers(OPEN_WZ)[-1]
    assert opening > 0
    assert radio.numbers(CLOSE_WZ)[-1] == 100.0  # closed whenever the device finds the room warm enough
    assert radio.setpoints(WZ)[-1] == 22.5  # the target with its offset and the safety margin
    # A small change is not worth the radio, a larger one is
    sent = len(radio.numbers("number.wz_external_temperature_input"))
    hass.states.async_set(SENSOR, "19.1")
    await service(hass, "set_temperature", temperature=21.5)
    assert len(radio.numbers("number.wz_external_temperature_input")) == sent
    hass.states.async_set(SENSOR, "19.5")
    await service(hass, "set_temperature", temperature=21.0)
    assert radio.numbers("number.wz_external_temperature_input")[-1] == 19.5
    # The room sensor fails: the device must not go on judging on the last room temperature it got,
    # which no longer moves. By itself it only falls back to its own sensor after two hours.
    hass.states.async_set(SENSOR, "unavailable")
    await _later(hass, freezer, 6)
    assert chosen == ["remote_temperature"]  # a short gap changes nothing
    await _later(hass, freezer, 12)
    assert hass.states.get(ENTITY).attributes["sensor_stale"] is True
    assert chosen == ["remote_temperature", "local_temperature"]
    assert radio.setpoints(WZ)[-1] == 20.5  # the plain target with its offset, on the device's own sensor
    # Back again: first the fresh room temperature, then the device listens to it
    radio.calls.clear()
    hass.states.async_set(SENSOR, "20.0")
    await hass.async_block_till_done()
    assert radio.numbers("number.wz_external_temperature_input") == [20.0]
    assert chosen[-1] == "remote_temperature"
    assert radio.setpoints(WZ)[-1] == 22.5


async def _unusual_setup(hass):
    devices(hass)
    pushes = []

    async def _push(call: ServiceCall):
        pushes.append(call.data)

    hass.services.async_register("notify", "phone", _push)
    hass.states.async_set("input_boolean.focus", "on")  # a focus mode keeps ordinary questions away
    entry = await setup(hass, notify_service="notify.phone", quiet_entity="input_boolean.focus")
    await service(hass, "set_temperature", temperature=21.0, hvac_mode="heat")
    await hass.services.async_call("thermgenie", "set_wellbeing", {"entity_id": ENTITY, "enabled": True}, blocking=True)
    return entry, pushes


async def test_an_unusual_answer_on_a_dashboard_asks_there_not_by_push(hass, radio):
    from homeassistant.core import Context

    entry, pushes = await _unusual_setup(hass)
    tablet = await hass.auth.async_create_user("Tablet")
    with patch("custom_components.thermgenie.feel.FeelLearner._unusual", return_value=True):
        await hass.services.async_call("thermgenie", "feel", {"entity_id": ENTITY, "feeling": "hot"}, blocking=True, context=Context(user_id=tablet.id))
        await hass.async_block_till_done()
    feel = hass.states.get(ENTITY).attributes["feel"]
    assert feel["checking"] is True
    assert (feel["checking_via"], feel["checking_user"]) == ("dashboard", tablet.id)
    assert pushes == []


async def test_an_unusual_answer_by_push_gets_its_question_by_push_even_in_a_focus_mode(hass, radio):
    entry, pushes = await _unusual_setup(hass)
    action = f"THERMGENIE_FEEL_hot_{entry.entry_id}"
    with patch("custom_components.thermgenie.feel.FeelLearner._unusual", return_value=True):
        hass.bus.async_fire("mobile_app_notification_action", {"action": action})
        await hass.async_block_till_done()
    assert len(pushes) == 1
    assert any(a["action"].startswith("THERMGENIE_WHY_") for a in pushes[0]["data"]["actions"])
    assert hass.states.get(ENTITY).attributes["feel"]["checking_via"] == "push"


async def test_a_thermostat_falling_into_its_own_schedule_is_no_turn_of_the_knob(hass, radio):
    devices(hass)
    await setup(hass)
    await service(hass, "set_temperature", temperature=21.0, hvac_mode="heat")
    await hass.services.async_call("thermgenie", "set_wellbeing", {"entity_id": ENTITY, "enabled": True}, blocking=True)
    await hass.async_block_till_done()
    later = dt_util.utcnow() + timedelta(minutes=2)
    with patch("homeassistant.util.dt.utcnow", return_value=later):
        old = hass.states.get(WZ)
        command = hass.states.get(ENTITY).attributes["devices"][WZ]["command"]
        hass.states.async_set(WZ, "auto", {**old.attributes, "temperature": command})
        await hass.async_block_till_done()
        hass.states.async_set(WZ, "auto", {**old.attributes, "temperature": 16.0})  # its own schedule
        await hass.async_block_till_done()
    async_fire_time_changed(hass, later + timedelta(seconds=10))
    await hass.async_block_till_done()
    assert hass.states.get("sensor.wohnbereich_feeling").state != "hot"


async def _cycle(hass, freezer, minutes=5):
    freezer.tick(timedelta(minutes=minutes))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


async def test_a_lost_command_is_sent_again_and_a_deaf_device_is_a_fault(hass, radio, freezer):
    devices(hass)
    hass.states.async_set(SENSOR, "19.0")
    await setup(hass)
    await service(hass, "set_temperature", temperature=21.0, hvac_mode="heat")
    climate = hass.data["climate"].get_entity(ENTITY)
    wz = climate._devices[0]
    # The radio took it, the device never reports anything back and keeps an old setpoint
    hass.states.async_set(WZ, "heat", {**hass.states.get(WZ).attributes, "temperature": 32.0})
    await hass.async_block_till_done()
    wz.answered = False  # that state above stands for the old value, not an answer
    sent = len(radio.setpoints(WZ))
    for _ in range(3):
        await _cycle(hass, freezer)
    assert len(radio.setpoints(WZ)) > sent
    attributes = hass.states.get(ENTITY).attributes
    assert {"kind": "command", "device": hass.states.get(WZ).name} in attributes["faults"]
    assert hass.states.get("binary_sensor.wohnbereich_fault").state == "on"


async def test_a_device_that_answers_is_not_sent_again(hass, radio, freezer):
    devices(hass)
    await setup(hass)
    await service(hass, "set_temperature", temperature=21.0, hvac_mode="heat")
    climate = hass.data["climate"].get_entity(ENTITY)
    for device in climate._devices[:2]:
        await _touch(hass, device.entity_id, "heat", temperature=device.command)
    radio.calls.clear()
    await _cycle(hass, freezer)
    await _cycle(hass, freezer)
    assert all(d.resent == 0 for d in climate._devices)
    assert hass.states.get(ENTITY).attributes["faults"] == []
    assert hass.states.get("binary_sensor.wohnbereich_fault").state == "off"


async def test_a_silent_sensor_and_a_dead_device_are_faults(hass, radio, freezer):
    devices(hass)
    await setup(hass)
    await service(hass, "set_temperature", temperature=21.0, hvac_mode="heat")
    hass.states.async_set(KU, "unavailable")
    freezer.tick(timedelta(hours=3))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    kinds = [f["kind"] for f in hass.states.get(ENTITY).attributes["faults"]]
    assert "sensor" in kinds and "device" in kinds


async def test_a_device_away_for_a_moment_is_no_fault(hass, radio, freezer):
    devices(hass)
    await setup(hass)
    await service(hass, "set_temperature", temperature=21.0, hvac_mode="heat")
    hass.states.async_set(KU, "unavailable")
    await hass.async_block_till_done()
    await _cycle(hass, freezer, minutes=1)
    assert hass.states.get(ENTITY).attributes["faults"] == []
    hass.states.async_set(SENSOR, "21.0")
    await _cycle(hass, freezer, minutes=5)
    assert [f["kind"] for f in hass.states.get(ENTITY).attributes["faults"]] == ["device"]



async def test_a_field_emptied_in_the_settings_stays_empty_after_saving(hass, radio):
    # What the setup wizard stored stays in the data of the entry. The settings only wrote the options,
    # so a window contact, an air conditioner or an outdoor sensor taken out there came back from below
    devices(hass)
    entry = await setup(hass)
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    await _page(hass, flow, "devices")
    await hass.config_entries.options.async_configure(flow["flow_id"], {"temperature_sensor": SENSOR, "heaters": [KU]})
    await _page(hass, flow, "outdoor")
    await hass.config_entries.options.async_configure(flow["flow_id"], {"outdoor_off_above": 20, "outdoor_on_below": 17})
    await _page(hass, flow, "save")
    await hass.async_block_till_done()
    conf = entry.runtime_data.climate.conf
    assert conf.get("window_sensor") is None
    assert conf.get("cooler") is None
    assert conf.get("outdoor_sensor") is None
    assert conf["heaters"] == [KU]
    # and the settings do not offer the old values again
    again = await hass.config_entries.options.async_init(entry.entry_id)
    assert "summer" not in again["menu_options"]


async def _arrive_after_airing(hass, entry, monkeypatch):
    """Bring a room in Thermal Wellbeing to the end of the gentle way back after airing."""
    climate = entry.runtime_data.climate
    await service(hass, "set_temperature", temperature=21.0, hvac_mode="heat")
    await climate.async_set_wellbeing(True)
    felt = {"target": 21.0}
    monkeypatch.setattr(entry.runtime_data.feel, "target", lambda m: felt["target"])
    hass.states.async_set(SENSOR, "19.0")
    await hass.async_block_till_done()
    climate._start_recovery(dt_util.utcnow())
    hass.states.async_set(SENSOR, "21.0")
    await hass.async_block_till_done()
    assert climate._control_target(dt_util.utcnow()) == 21.0  # the room is there
    assert not climate.recovering and entry.runtime_data.airing.watch is not None
    return climate, felt


async def test_in_wellbeing_the_afterglow_after_airing_is_learned_although_the_target_moves_by_itself(hass, radio, freezer, monkeypatch):
    # Living room: in 182 hours of Thermal Wellbeing the target moved 73 times without anybody asking,
    # about every two and a half hours. Watching the afterglow takes 90 minutes and every such move
    # threw the measurement away, so the rise after airing was hardly ever learned there
    devices(hass)
    entry = await setup(hass)
    climate, felt = await _arrive_after_airing(hass, entry, monkeypatch)
    airing = entry.runtime_data.airing
    freezer.tick(timedelta(minutes=20))
    hass.states.async_set(SENSOR, "21.6")  # the afterglow carries the room on
    await hass.async_block_till_done()
    climate._track_airing()
    felt["target"] = 21.5  # what feels right moved on with the hour, nobody asked for anything
    freezer.tick(timedelta(minutes=20))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert climate.active_target == 21.5
    climate._track_airing()
    assert airing.watch is not None
    freezer.tick(timedelta(minutes=60))
    climate._track_airing()
    assert airing.count == 1 and airing.last_overshoot == 0.6
    assert airing.rate < 1.0


async def test_in_wellbeing_a_target_that_sinks_by_itself_is_no_overshoot_after_airing(hass, radio, freezer, monkeypatch):
    devices(hass)
    entry = await setup(hass)
    climate, felt = await _arrive_after_airing(hass, entry, monkeypatch)
    airing = entry.runtime_data.airing
    felt["target"] = 20.5  # towards the night it may be cooler: the room now lies above, but nothing carried it there
    freezer.tick(timedelta(minutes=20))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert climate.active_target == 20.5
    freezer.tick(timedelta(minutes=80))
    climate._track_airing()
    assert airing.count == 1 and airing.last_overshoot == 0.0
    assert airing.rate > 1.0


async def test_in_wellbeing_an_answer_or_another_preset_ends_watching_the_afterglow(hass, radio, monkeypatch):
    devices(hass)
    entry = await setup(hass)
    climate, _felt = await _arrive_after_airing(hass, entry, monkeypatch)
    airing = entry.runtime_data.airing
    await climate.async_feel("good")  # the target stays, but somebody spoke: the room is not left alone any more
    assert airing.watch is None
    airing.arrived(dt_util.utcnow().timestamp(), 21.0, 21.0, climate._airing_wish())
    await service(hass, "set_preset_mode", preset_mode="eco")
    climate._track_airing()
    assert airing.watch is None and airing.count == 0


async def test_what_was_learned_right_before_the_thermostat_is_set_up_again_is_kept(hass, radio, hass_storage):
    # Learned things are written half a minute later. A setting that sets the thermostat up again within
    # that time read the old file, and the next save wrote over what the old one had still put there
    devices(hass)
    entry = await setup(hass)
    await service(hass, "set_hvac_mode", hvac_mode="heat")
    await entry.runtime_data.climate.async_feel("cold")
    assert len(entry.runtime_data.feel.answers) == 1
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert len(entry.runtime_data.feel.answers) == 1


async def test_a_window_contact_away_for_a_moment_does_not_close_the_window(hass, radio):
    # Both window contacts were unavailable 15 times in a week, for a few minutes around every restart
    # of the radio. That counted as closed: with the window open the room was heated again.
    devices(hass)
    hass.states.async_set(SENSOR, "19.0")
    hass.states.async_set(WINDOW, "off")
    entry = await setup(hass)
    await service(hass, "set_temperature", temperature=21.0, hvac_mode="heat")
    hass.states.async_set(WINDOW, "on")
    await hass.async_block_till_done()
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=121))
    await hass.async_block_till_done()
    assert hass.states.get(ENTITY).attributes["blocked_by"] == "window"
    radio.calls.clear()
    hass.states.async_set(WINDOW, "unavailable")
    await hass.async_block_till_done()
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=300))
    await hass.async_block_till_done()
    assert hass.states.get(ENTITY).attributes["blocked_by"] == "window"
    assert all(value == 7.0 for value in radio.setpoints(KU))
    # Home Assistant itself starts again while the contact is still away: the window stays open
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(ENTITY).attributes["blocked_by"] == "window"
    assert all(value == 7.0 for value in radio.setpoints(KU))
    hass.states.async_set(WINDOW, "off")  # back and closed
    await hass.async_block_till_done()
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=500))
    await hass.async_block_till_done()
    assert hass.states.get(ENTITY).attributes["blocked_by"] is None


async def test_steps_by_hand_without_a_preset_do_not_shift_wellbeing(hass, radio):
    # Bedroom: 12 of 14 kept answers were setpoints changed by hand without a preset, each measured from
    # the value before it. Two steps down and Thermal Wellbeing started another step below.
    devices(hass)
    hass.states.async_set(SENSOR, "19.0")
    entry = await setup(hass)
    await service(hass, "set_temperature", temperature=20.0, hvac_mode="heat")
    await service(hass, "set_temperature", temperature=19.5)
    await service(hass, "set_temperature", temperature=19.0)
    assert [a for a in entry.runtime_data.feel.answers if a.preset.endswith("_none")] == []
    await hass.services.async_call("thermgenie", "set_wellbeing", {"entity_id": ENTITY, "enabled": True}, blocking=True)
    await hass.async_block_till_done()
    assert hass.states.get(ENTITY).attributes["temperature"] == 19.0


async def test_a_last_state_that_cannot_be_read_does_not_keep_the_thermostat_from_starting(hass, radio):
    devices(hass)
    hass.states.async_set(SENSOR, "19.0")
    mock_restore_cache(hass, [State(ENTITY, "heat", {"profiles": "broken", "routines": "broken", "aired": 3})])
    await setup(hass)
    state = hass.states.get(ENTITY)
    assert state is not None and state.state == "heat"
    await service(hass, "set_temperature", temperature=21.0)
    assert radio.setpoints(KU) != []


async def test_the_settings_refuse_limits_the_wrong_way_round(hass, radio):
    # Release above the block: the heating went off and on with every round
    devices(hass)
    entry = await setup(hass)
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    await _page(hass, flow, "outdoor")
    page = await hass.config_entries.options.async_configure(flow["flow_id"], {"outdoor_off_above": 16.0, "outdoor_on_below": 18.0})
    assert page["errors"] == {"base": "outdoor_limits"}
    page = await hass.config_entries.options.async_configure(flow["flow_id"], {"outdoor_off_above": 18.0, "outdoor_on_below": 16.0})
    assert page.get("errors") in (None, {})


async def test_a_deleted_thermostat_takes_what_it_had_learned_with_it(hass, radio, hass_storage):
    devices(hass)
    entry = await setup(hass)
    await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert f"thermgenie.{entry.entry_id}" in hass_storage
    await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    assert f"thermgenie.{entry.entry_id}" not in hass_storage


async def test_a_window_contact_gone_for_good_does_not_keep_the_room_cold(hass, radio):
    # An empty battery with the window open: the contact holds the window open for half an hour, then
    # the room is heated again and the card says what is wrong
    devices(hass)
    hass.states.async_set(SENSOR, "19.0")
    hass.states.async_set(WINDOW, "off")
    await setup(hass)
    await service(hass, "set_temperature", temperature=21.0, hvac_mode="heat")
    hass.states.async_set(WINDOW, "on")
    await hass.async_block_till_done()
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=121))
    await hass.async_block_till_done()
    hass.states.async_set(WINDOW, "unavailable")
    await hass.async_block_till_done()
    assert hass.states.get(ENTITY).attributes["blocked_by"] == "window"
    assert {"kind": "window"} not in hass.states.get(ENTITY).attributes["faults"]
    with patch("homeassistant.util.dt.utcnow", return_value=dt_util.utcnow() + timedelta(minutes=31)):
        async_fire_time_changed(hass, dt_util.utcnow())
        await hass.async_block_till_done()
        state = hass.states.get(ENTITY)
        assert state.attributes["blocked_by"] is None
        assert {"kind": "window"} in state.attributes["faults"]
    hass.states.async_set(WINDOW, "on")  # it is back and the window is still open
    await hass.async_block_till_done()
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=121))
    await hass.async_block_till_done()
    state = hass.states.get(ENTITY)
    assert state.attributes["blocked_by"] == "window"
    assert {"kind": "window"} not in state.attributes["faults"]
