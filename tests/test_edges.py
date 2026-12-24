"""Tests of the paths that only run when something goes wrong or is rarely used."""

import asyncio
from datetime import timedelta
from unittest.mock import AsyncMock, patch

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import ServiceCall, ServiceRegistry, State
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed, mock_restore_cache

from custom_components.thermgenie import CARD_URL, async_setup, async_unload_entry
from custom_components.thermgenie.climate import ThermGenieClimate, feeling_for_step
from custom_components.thermgenie.const import DOMAIN
from custom_components.thermgenie.valves import ValveWatch, valve_position, waste_heat

from .test_climate import AC, ENTITY, KU, OPEN_WZ, SENSOR, WINDOW, WZ, _config_entities, _later, _unusual_setup, devices, radio, service, setup, valves  # noqa: F401
from .test_routines import CASCADE, FAN, FOCUS, LOCAL_NOON, NOW, PERSON, SLEEP, SZ_ENTITY, cascade_entities, fans, lock_setup, pushes, tick  # noqa: F401
from .test_valves import Room

# Setup, migration and unloading


async def test_the_card_is_served_to_every_dashboard(hass):
    hass.config.components.add("frontend")
    hass.http = AsyncMock()
    with patch("custom_components.thermgenie.add_extra_js_url") as added:
        assert await async_setup(hass, {})
    served = hass.http.async_register_static_paths.call_args.args[0][0]
    assert served.url_path == CARD_URL and served.path.endswith("thermgenie-card.js")
    assert added.call_args.args[1].startswith(f"{CARD_URL}?v=")  # a new version gets past the cache of the browser
    assert hass.services.has_service(DOMAIN, "feel")


async def test_an_entry_written_by_a_newer_version_is_left_alone(hass, radio):
    devices(hass)
    entry = MockConfigEntry(domain=DOMAIN, title="Wohnbereich", version=4, data={"temperature_sensor": SENSOR, "heaters": [WZ], "new": "thing"})
    entry.add_to_hass(hass)
    assert not await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.MIGRATION_ERROR
    assert entry.version == 4 and entry.data["new"] == "thing"
    assert hass.states.get(ENTITY) is None


async def test_the_season_select_of_the_first_version_leaves_with_the_season(hass, radio):
    devices(hass)
    entry = MockConfigEntry(domain=DOMAIN, title="Wohnbereich", version=1, data={"temperature_sensor": SENSOR, "heaters": [WZ], "season_entity": "input_select.x"})
    entry.add_to_hass(hass)
    registry = er.async_get(hass)
    old = registry.async_get_or_create("select", DOMAIN, f"{entry.entry_id}_season", config_entry=entry)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.version == 3
    assert registry.async_get(old.entity_id) is None
    assert hass.states.get(ENTITY).state == "off"


async def test_learned_values_that_cannot_be_read_start_again_and_the_rest_is_kept(hass, radio, hass_storage, caplog):
    devices(hass)
    entry = MockConfigEntry(domain=DOMAIN, title="Wohnbereich", data={"temperature_sensor": SENSOR, "heaters": [WZ]})
    entry.add_to_hass(hass)
    hass_storage[f"{DOMAIN}.{entry.entry_id}"] = {
        "version": 1,
        "key": f"{DOMAIN}.{entry.entry_id}",
        "data": {"factors": {"low": 1.3}, "feel": {"answers": [{"broken": True}]}, "airing": {"rate": "fast"}, "valve_model": {"trim": 12.5, "estimators": "nonsense"}},
    }
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    runtime = entry.runtime_data
    assert runtime.learner.factors == {"low": 1.3}  # what can be read stays
    assert runtime.model.trim == 12.5
    assert runtime.feel.answers == [] and runtime.airing.rate == 1.0  # what cannot starts again
    assert "FeelLearner had learned cannot be read" in caplog.text
    assert hass.states.get(ENTITY).state == "off"


async def test_a_thermostat_that_cannot_be_unloaded_keeps_running_and_saves_nothing_half(hass, radio):
    devices(hass)
    entry = await setup(hass)
    with patch.object(hass.config_entries, "async_unload_platforms", return_value=False), patch.object(entry.runtime_data.store, "async_save") as saved:
        assert not await async_unload_entry(hass, entry)
        assert not saved.called
    assert entry.runtime_data.climate.hass is hass  # still there


async def test_unloading_leaves_no_listener_and_no_timer_behind(hass, radio, freezer):
    devices(hass)
    valves(hass)
    hass.states.async_set(SENSOR, "19.0")
    hass.states.async_set(PERSON, "home")
    hass.states.async_set(SLEEP, "off")
    entry = await setup(hass, valve_control={WZ: OPEN_WZ}, presence_entity=PERSON, sleep_entity=SLEEP, boost_minutes=30, lock_enabled=False)
    await service(hass, "set_hvac_mode", hvac_mode="heat")
    await service(hass, "set_preset_mode", preset_mode="boost")
    hass.states.async_set(WINDOW, "on")  # a window delay is running as well
    await hass.async_block_till_done()
    runtime = entry.runtime_data
    assert runtime.listeners
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert runtime.listeners == []
    radio.calls.clear()
    for entity, value in ((SENSOR, "17.0"), (WZ, "off"), (WINDOW, "off"), (SLEEP, "on"), (PERSON, "not_home"), (OPEN_WZ, "50")):
        hass.states.async_set(entity, value)
    hass.bus.async_fire("mobile_app_notification_action", {"action": f"THERMGENIE_FEEL_cold_{entry.entry_id}"})
    await hass.async_block_till_done()
    await _later(hass, freezer, 45)  # the boost time, the window delay and several rounds
    assert radio.calls == []
    assert hass.states.get(ENTITY).state == "unavailable"


# Settings on the device page


async def test_switches_and_times_of_the_device_page_save_their_setting(hass, radio):
    devices(hass)
    hass.states.async_set(SLEEP, "off")
    entry = await setup(hass, sleep_entity=SLEEP)
    settings = _config_entities(hass, entry)
    await hass.services.async_call("switch", "turn_on", {"entity_id": settings["hold_devices"].entity_id}, blocking=True)
    assert entry.options["hold_devices"] is True
    await hass.services.async_call("time", "set_value", {"entity_id": settings["wake_fallback"].entity_id, "time": "06:40:00"}, blocking=True)
    assert entry.options["wake_fallback"] == "06:40:00"
    assert hass.states.get(settings["wake_fallback"].entity_id).state == "06:40:00"
    climate = entry.runtime_data.climate
    assert climate.conf["hold_devices"] is True and climate.conf["wake_fallback"] == "06:40:00"  # without a new setup

    routine = settings["routine_sleep"].entity_id
    await hass.services.async_call("switch", "turn_off", {"entity_id": routine}, blocking=True)
    assert "sleep" in climate.routines.off and hass.states.get(routine).state == "off"
    await hass.services.async_call("switch", "turn_on", {"entity_id": routine}, blocking=True)
    assert climate.routines.off == set() and hass.states.get(routine).state == "on"

    wellbeing = er.async_get(hass).async_get_entity_id("switch", DOMAIN, f"{entry.entry_id}_wellbeing")
    await hass.services.async_call("switch", "turn_on", {"entity_id": wellbeing}, blocking=True)
    assert climate.wellbeing is True and hass.states.get(wellbeing).state == "on"
    await hass.services.async_call("switch", "turn_on", {"entity_id": wellbeing}, blocking=True)  # already on: nothing happens
    assert climate.wellbeing is True


# Sensors and valves that report nothing usable


async def test_valves_and_power_sensors_that_are_gone_count_as_unknown(hass):
    hass.states.async_set("sensor.ventil", "unavailable")
    hass.states.async_set("sensor.pc", "unknown", {"unit_of_measurement": "W"})
    assert valve_position(hass, "sensor.ventil") is None
    assert valve_position(hass, "sensor.nicht_da") is None
    assert waste_heat(hass, ["sensor.pc", "sensor.nicht_da"]) is None


async def test_text_from_a_sensor_is_no_reading(hass, radio):
    devices(hass)
    hass.states.async_set(SENSOR, "kaputt")
    hass.states.async_set("sensor.nah", "viel")
    hass.states.async_set(FAN, "off")
    entry = await setup(hass, air_fan=FAN, air_compare_sensor="sensor.nah")
    climate = entry.runtime_data.climate
    assert climate.real_temperature() is None
    assert climate.routines._number("air_compare_sensor") is None
    assert hass.states.get(ENTITY).attributes["current_temperature"] is None


async def test_the_room_watch_ends_its_warning_once_the_room_cools_again():
    room = Room()
    watch = ValveWatch(room)
    start = dt_util.utcnow()
    temps = [23.6 + 0.09 * i for i in range(14)] + [24.8, 24.7, 24.4]
    for i, temp in enumerate(temps):
        room.current_temperature = temp
        await watch._async_check_room(start + timedelta(minutes=5 * i))
    assert len(room.pushes) == 1  # warned once, not with every reading
    assert "room" not in watch.stuck
    assert room.logs[-1] == "Der Raum wird nicht mehr wärmer."


async def test_a_device_that_is_gone_is_not_expected_to_close(hass, radio, pushes, freezer):  # noqa: F811
    hass.states.async_set(KU, "heat", {"hvac_modes": ["off", "heat"], "min_temp": 5, "max_temp": 30})
    hass.states.async_set(SENSOR, "21.0")
    hass.states.async_set("sensor.ventil", "40")
    entry = MockConfigEntry(domain=DOMAIN, title="Wohnbereich", data={"temperature_sensor": SENSOR, "heaters": [KU], "valves": {KU: "sensor.ventil"}, "notify_service": "notify.handy"})
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    hass.states.async_set(KU, "unavailable")
    await _later(hass, freezer, 40)
    await _later(hass, freezer, 40)
    climate = entry.runtime_data.climate
    assert climate.valves.stuck == {}  # nobody knows what it was told last, so the open valve is no fault of its own
    assert {"kind": "device", "device": "ku"} in climate.faults


# Faults of the regulation


async def test_a_radiator_that_stays_cold_and_a_room_that_warms_by_itself_are_faults_with_an_issue(hass, radio):
    devices(hass)
    valves(hass)
    hass.states.async_set(SENSOR, "19.0")
    entry = await setup(hass, valve_control={WZ: OPEN_WZ})
    await service(hass, "set_temperature", temperature=21.0, hvac_mode="heat")
    climate = entry.runtime_data.climate
    climate._planner.no_heat = True
    climate.valves.stuck["room"] = 0.8
    climate.async_write_ha_state()
    kinds = [fault["kind"] for fault in hass.states.get(ENTITY).attributes["faults"]]
    assert kinds == ["no_heat", "room"]
    from homeassistant.helpers import issue_registry as ir

    issues = ir.async_get(hass)
    assert issues.async_get_issue(DOMAIN, f"{entry.entry_id}_no_heat") is not None
    assert issues.async_get_issue(DOMAIN, f"{entry.entry_id}_room") is not None


async def test_closed_valves_under_valve_control_mean_idle_whatever_the_room_needs(hass, radio):
    devices(hass)
    valves(hass)
    hass.states.async_set(SENSOR, "22.0")
    await setup(hass, heaters=[WZ], cooler=None, offsets={}, valve_control={WZ: OPEN_WZ})
    await service(hass, "set_temperature", temperature=21.0, hvac_mode="heat")
    assert radio.numbers(OPEN_WZ)[-1] == 0.0
    assert hass.states.get(ENTITY).attributes["hvac_action"] == "idle"


async def test_fan_only_passes_through_and_shows_as_fan(hass, radio):
    devices(hass)
    hass.states.async_set(AC, "off", {"hvac_modes": ["off", "cool", "fan_only"], "min_temp": 16, "max_temp": 30})
    await setup(hass)
    await service(hass, "set_hvac_mode", hvac_mode="fan_only")
    assert radio.modes(AC)[-1] == "fan_only"
    assert hass.states.get(ENTITY).attributes["hvac_action"] == "fan"


async def test_a_mode_whose_device_left_the_room_ends_off(hass, radio):
    devices(hass)
    mock_restore_cache(hass, [State(ENTITY, "cool", {"profile": "cool"})])
    await setup(hass, cooler=None)
    assert hass.states.get(ENTITY).state == "off"


async def test_a_kept_airing_that_cannot_be_read_is_dropped(hass, radio):
    devices(hass)
    mock_restore_cache(hass, [State(ENTITY, "heat", {"profile": "heat", "aired": ["2026-12-01T10:00:00+00:00", "warm"]})])
    entry = await setup(hass)
    assert hass.states.get(ENTITY).state == "heat"
    assert entry.runtime_data.climate.recovering is False


async def test_radio_errors_are_logged_and_the_round_goes_on(hass, radio, freezer, caplog):
    devices(hass)
    valves(hass)
    hass.states.async_set(SENSOR, "19.0")
    entry = await setup(hass, valve_control={WZ: OPEN_WZ})
    await service(hass, "set_temperature", temperature=21.0, hvac_mode="heat")
    radio.fail.add(OPEN_WZ)
    hass.states.async_set(OPEN_WZ, "55")  # not where it should be: sent again
    await entry.runtime_data.climate.async_regulate_now()
    assert f"valve command to {OPEN_WZ} failed" in caplog.text
    assert radio.setpoints(KU) != []
    assert hass.states.get(ENTITY).attributes["faults"] == []  # a lost command is tried again, that is no fault of ours


async def test_commands_go_out_as_service_calls_with_a_time_limit(hass, caplog):
    """Without the stand-in for the radio: the real calls, and a device that never answers does not hold the round."""
    devices(hass)
    valves(hass)
    hass.states.async_set(SENSOR, "19.0")
    calls = []
    hanging = set()
    original = ServiceRegistry.async_call

    async def _call(self, domain, name, data=None, *args, **kwargs):
        target = (data or {}).get("entity_id")
        if target not in (WZ, OPEN_WZ):
            return await original(self, domain, name, data, *args, **kwargs)
        if target in hanging:
            await asyncio.sleep(3600)
        calls.append((domain, name, dict(data), kwargs.get("blocking")))
        return None

    with patch.object(ServiceRegistry, "async_call", _call), patch("custom_components.thermgenie.climate.COMMAND_TIMEOUT_SEC", 0.01):
        entry = await setup(hass, heaters=[WZ], cooler=None, offsets={}, valve_control={WZ: OPEN_WZ})
        await service(hass, "set_temperature", temperature=21.0, hvac_mode="heat")
        assert ("climate", "set_temperature", {"entity_id": WZ, "temperature": 21.0}, True) in calls
        assert ("number", "set_value", {"entity_id": OPEN_WZ, "value": 100.0}, True) in calls
        hanging.update((WZ, OPEN_WZ))
        hass.states.async_set(OPEN_WZ, "40")
        await service(hass, "set_temperature", temperature=22.0)
    assert f"valve command to {OPEN_WZ} failed" in caplog.text and f"command to {WZ} failed" in caplog.text
    state = hass.states.get(ENTITY)
    assert state.attributes["temperature"] == 22.0 and state.attributes["faults"] == []
    assert entry.runtime_data.climate.devices[0].command is None  # sent again in the next round


# Thermal Wellbeing: reasons and the knob


def test_a_tiny_step_says_nothing():
    assert feeling_for_step(0.2) == "good"
    assert [feeling_for_step(step) for step in (0.5, 1.5, -0.5, -1.5)] == ["cool", "cold", "warm", "hot"]


async def test_the_reason_for_an_unusual_answer_keeps_it_out_of_what_is_learned(hass, radio):
    entry, sent = await _unusual_setup(hass)
    logged = []

    async def _log(call: ServiceCall):
        logged.append(call.data["message"])

    hass.services.async_register("logbook", "log", _log)
    feel = entry.runtime_data.feel
    with patch("custom_components.thermgenie.feel.FeelLearner._unusual", return_value=True):
        hass.bus.async_fire("mobile_app_notification_action", {"action": f"THERMGENIE_FEEL_hot_{entry.entry_id}"})
        await hass.async_block_till_done()
    assert feel.checking is not None and feel.answers[-1].weight == 1.0
    hass.bus.async_fire("mobile_app_notification_action", {"action": f"THERMGENIE_WHY_other_{entry.entry_id}", "reply_text": "  Sauna im Haus  "})
    hass.bus.async_fire("mobile_app_notification_action", {"action": "THERMGENIE_WHY_sport_somebody_else"})
    hass.bus.async_fire("mobile_app_notification_action", {"action": f"THERMGENIE_WHY_nonsense_{entry.entry_id}"})
    await hass.async_block_till_done()
    assert feel.checking is None
    assert (feel.answers[-1].weight, feel.answers[-1].reason) == (0.0, "other:Sauna im Haus")
    assert any("Sauna im Haus" in message for message in logged)
    assert hass.states.get(ENTITY).attributes["feel"]["exceptions"][0]["reason"] == "other:Sauna im Haus"


async def test_an_answer_by_accident_is_undone_and_a_named_reason_is_logged(hass, radio):
    entry, _sent = await _unusual_setup(hass)
    logged = []

    async def _log(call: ServiceCall):
        logged.append(call.data["message"])

    hass.services.async_register("logbook", "log", _log)
    feel = entry.runtime_data.feel
    before = hass.states.get(ENTITY).attributes["temperature"]
    with patch("custom_components.thermgenie.feel.FeelLearner._unusual", return_value=True):
        await hass.services.async_call(DOMAIN, "feel", {"entity_id": ENTITY, "feeling": "hot"}, blocking=True)
        await hass.async_block_till_done()
        assert hass.states.get(ENTITY).attributes["temperature"] < before
        await hass.services.async_call(DOMAIN, "explain_feeling", {"entity_id": ENTITY, "reason": "mistake"}, blocking=True)
        await hass.async_block_till_done()
        assert feel.answers == [] and hass.states.get(ENTITY).attributes["temperature"] == before
        await hass.services.async_call(DOMAIN, "feel", {"entity_id": ENTITY, "feeling": "hot"}, blocking=True)
        await hass.services.async_call(DOMAIN, "explain_feeling", {"entity_id": ENTITY, "reason": "sport"}, blocking=True)
        await hass.async_block_till_done()
    assert (feel.answers[-1].weight, feel.answers[-1].reason) == (0.0, "sport")
    assert logged[-2:] == ["Accidental change undone, nothing learned", "The last answer does not count for later: sport."]
    # A reason without an answer waiting for one changes nothing
    await hass.services.async_call(DOMAIN, "explain_feeling", {"entity_id": ENTITY, "reason": "normal"}, blocking=True)
    assert len(feel.answers) == 1


async def test_a_knob_that_is_not_ours_to_read_is_no_answer(hass, radio, freezer):
    devices(hass)
    entry = await setup(hass)
    await service(hass, "set_temperature", temperature=21.0, hvac_mode="heat")
    climate = entry.runtime_data.climate
    await climate.async_set_wellbeing(True)
    attributes = dict(hass.states.get(KU).attributes)
    old = State(KU, "heat", {**attributes, "temperature": 21.0})
    # right after our own command the device may still report the old value
    assert climate._knob(KU, old, State(KU, "heat", {**attributes, "temperature": 23.0})) is None
    freezer.tick(timedelta(seconds=60))
    assert climate._knob(KU, old, State(KU, "heat", {**attributes, "temperature": 23.0})) == pytest.approx(2.0)
    assert climate._knob(KU, old, State(KU, "heat", {**attributes, "temperature": None})) is None  # no setpoint reported
    assert climate._knob(AC, State(AC, "heat", {"temperature": 21.0}), State(AC, "heat", {"temperature": 23.0})) is None  # not a radiator
    assert climate._knob("climate.fremd", old, State(KU, "heat", {**attributes, "temperature": 23.0})) is None
    assert climate._device_changed_by_hand("climate.fremd", old) is False


# Messages


async def test_messages_stay_quiet_when_nobody_is_home_or_a_focus_is_on(hass, radio):
    devices(hass)
    sent = []

    async def _push(call: ServiceCall):
        sent.append((call.service, dict(call.data)))

    hass.services.async_register("notify", "phone", _push)
    hass.services.async_register("notify", "echo", _push)
    hass.states.async_set(PERSON, "not_home")
    hass.states.async_set("input_boolean.focus", "off")
    entry = await setup(hass, notify_service="notify.phone", tts_service="notify.echo", tts_targets=["media_player.wz"], presence_entity=PERSON, quiet_entity="input_boolean.focus")
    climate = entry.runtime_data.climate
    await climate.async_ask("Titel", "Frage")
    await climate.async_speak("Achtung")
    await hass.async_block_till_done()
    assert sent == []  # nobody home
    hass.states.async_set(PERSON, "home")
    hass.states.async_set("input_boolean.focus", "on")
    await climate.async_ask("Titel", "Frage")
    await climate.async_speak("Achtung")
    await hass.async_block_till_done()
    assert sent == []  # a focus mode
    hass.states.async_set("input_boolean.focus", "off")
    await climate.async_ask("Titel", "Frage")
    await climate.async_speak("Achtung")
    await climate.async_notify("Titel", "Wichtig", "critical")
    await hass.async_block_till_done()
    assert [name for name, _data in sent] == ["phone", "echo", "phone"]
    assert sent[1][1] == {"message": "Achtung", "target": ["media_player.wz"], "data": {"type": "tts"}}
    assert sent[2][1]["data"]["push"]["sound"]["critical"] == 1


async def test_a_message_service_that_is_gone_or_not_set_stops_nothing(hass, radio, caplog):
    devices(hass)
    entry = await setup(hass, notify_service="notify.weg", tts_service="notify.auch_weg")
    climate = entry.runtime_data.climate
    await climate.async_notify("Titel", "Text")
    await climate.async_speak("Achtung")
    assert "push failed" in caplog.text and "announcement failed" in caplog.text
    climate.conf.update(notify_service="ohne_punkt", tts_service=None)
    caplog.clear()
    await climate.async_notify("Titel", "Text")
    await climate.async_speak("Achtung")
    assert caplog.text == ""


# Routines


async def test_people_whose_state_is_unknown_change_no_preset(hass, radio):
    devices(hass)
    hass.states.async_set(PERSON, "home")
    hass.states.async_set(SLEEP, "off")
    await setup(hass, presence_entity=PERSON, sleep_entity=SLEEP)
    await service(hass, "set_hvac_mode", hvac_mode="heat")
    await service(hass, "set_preset_mode", preset_mode="boost")
    hass.states.async_set(SLEEP, "unavailable")
    await hass.async_block_till_done()
    assert hass.states.get(ENTITY).attributes["preset_mode"] == "boost"
    hass.states.async_set(PERSON, "unknown")
    hass.states.async_set(SLEEP, "on")  # asleep, but nobody knows whether anybody is home
    await hass.async_block_till_done()
    assert hass.states.get(ENTITY).attributes["preset_mode"] == "boost"


async def test_a_setpoint_by_hand_survives_the_sleep_sensor_coming_back(hass, radio):
    devices(hass)
    hass.states.async_set(PERSON, "home")
    hass.states.async_set(SLEEP, "unavailable")
    await setup(hass, presence_entity=PERSON, sleep_entity=SLEEP)
    await service(hass, "set_temperature", temperature=20.5, hvac_mode="heat")
    hass.states.async_set(SLEEP, "on")
    await hass.async_block_till_done()
    attributes = hass.states.get(ENTITY).attributes
    assert (attributes["preset_mode"], attributes["temperature"]) == ("none", 20.5)


async def test_a_boost_kept_without_its_end_gets_its_full_time_again(hass, radio, freezer):
    devices(hass)
    freezer.move_to(NOW)
    mock_restore_cache(hass, [State(ENTITY, "heat", {"profile": "heat", "profiles": {"heat": {"target": 23.0, "preset": "boost"}}, "routines": {}})])
    await setup(hass, boost_minutes=20)
    assert hass.states.get(ENTITY).attributes["preset_mode"] == "boost"
    await _later(hass, freezer, 19)
    assert hass.states.get(ENTITY).attributes["preset_mode"] == "boost"
    await _later(hass, freezer, 2)
    assert hass.states.get(ENTITY).attributes["preset_mode"] == "comfort"


@pytest.mark.parametrize(("state", "attributes"), [("2026-07-01T05:03:00-07:00", {}), ("05:03:00", {}), ("05:03", {})])
async def test_the_fixed_time_is_read_from_a_sensor_as_well(hass, radio, freezer, state, attributes):
    devices(hass)
    freezer.move_to(NOW)  # 05:00 on the clock of the test
    hass.states.async_set("sensor.morgens", state, attributes)
    await setup(hass, wake_fallback_on=True, wake_fallback_entity="sensor.morgens", wake_fallback="01:00:00", period_min=2)
    await service(hass, "set_hvac_mode", hvac_mode="heat")
    await service(hass, "set_preset_mode", preset_mode="eco")
    for _ in range(4):
        await tick(hass, freezer, 2)
    assert hass.states.get(ENTITY).attributes["preset_mode"] == "comfort"


async def test_a_fixed_time_long_past_today_means_tomorrow(hass, radio, freezer):
    devices(hass)
    freezer.move_to(NOW)
    entry = await setup(hass, wake_fallback_on=True, wake_fallback="03:00:00")
    moment = entry.runtime_data.climate.routines._wake_moment(dt_util.utcnow())
    local = dt_util.as_local(moment)
    assert (local.hour, local.minute) == (3, 0)
    assert local.date() == (dt_util.as_local(NOW) + timedelta(days=1)).date()


async def test_the_air_fan_waits_for_its_second_sensor_and_leaves_the_night_to_the_cascade(hass, radio, freezer):
    devices(hass)
    cascade_entities(hass)
    hass.states.async_set(FAN, "off")
    hass.states.async_set(SENSOR, "19.0")
    started = []

    async def _fan(call: ServiceCall):
        started.append(call.service)

    hass.services.async_register("fan", "turn_on", _fan)
    hass.services.async_register("fan", "turn_off", _fan)
    fans(hass)
    entry = await setup(hass, **CASCADE, air_fan=FAN, air_compare_sensor="sensor.decke", period_min=2)
    await service(hass, "set_temperature", temperature=21.0, hvac_mode="heat")
    await tick(hass, freezer, 2)
    assert started == []  # the second sensor is not there: nobody knows whether the air is uneven
    hass.states.async_set("sensor.decke", "23.0")
    hass.states.async_set(FOCUS, "on")
    await tick(hass, freezer, 2)
    assert started == []  # the night cascade has the fan to itself
    await entry.runtime_data.climate.async_set_routine("cascade", False)
    await tick(hass, freezer, 2)
    assert started == ["turn_on"]


async def test_the_heat_guard_keeps_out_of_the_night_and_waits_for_somebody_far_away(hass, radio, freezer, pushes):  # noqa: F811
    devices(hass)
    freezer.move_to(LOCAL_NOON)
    hass.states.async_set(PERSON, "not_home")
    hass.states.async_set("sensor.gefuehlt", "25")
    hass.states.async_set("sensor.distanz", "500000")  # too far away to be on the way
    entry = await setup(hass, presence_entity=PERSON, guard_sensor="sensor.gefuehlt", guard_distance="sensor.distanz", guard_below=100000, notify_service="notify.handy", period_min=5)
    await service(hass, "set_hvac_mode", hvac_mode="cool")
    await service(hass, "set_hvac_mode", hvac_mode="off")
    for _ in range(8):
        await tick(hass, freezer, 5)
    assert hass.states.get(ENTITY).state == "off"
    hass.states.async_set("sensor.distanz", "50000")
    entry.runtime_data.climate.conf.update(guard_from="01:00:00", guard_until="02:00:00")  # not at this hour
    for _ in range(3):
        await tick(hass, freezer, 5)
    assert hass.states.get(ENTITY).state == "off"
    await entry.runtime_data.climate.async_set_routine("guard", False)
    entry.runtime_data.climate.conf.update(guard_from="08:00:00", guard_until="20:00:00")
    for _ in range(6):
        await tick(hass, freezer, 5)
    assert hass.states.get(ENTITY).state == "off" and pushes == []  # switched off: nothing starts


async def test_the_heat_guard_tells_when_the_air_conditioner_does_not_start(hass, radio, freezer, pushes):  # noqa: F811
    devices(hass)
    freezer.move_to(LOCAL_NOON)
    hass.states.async_set(PERSON, "not_home")
    hass.states.async_set("sensor.gefuehlt", "25")
    hass.states.async_set("sensor.distanz", "50000")
    await setup(hass, presence_entity=PERSON, guard_sensor="sensor.gefuehlt", guard_distance="sensor.distanz", notify_service="notify.handy", period_min=5)
    await service(hass, "set_hvac_mode", hvac_mode="cool")
    await service(hass, "set_hvac_mode", hvac_mode="off")
    radio.fail.add(AC)
    for _ in range(8):
        await tick(hass, freezer, 5)
    assert [push["title"] for push in pushes] == ["Heat guard failed"]


async def test_the_drying_limit_can_be_switched_off(hass, radio, freezer, pushes):  # noqa: F811
    devices(hass)
    hass.states.async_set(AC, "off", {"hvac_modes": ["off", "cool", "dry"], "min_temp": 16, "max_temp": 30})
    freezer.move_to(NOW)
    hass.states.async_set("sensor.tau", "8")
    entry = await setup(hass, dry_dew_sensor="sensor.tau", notify_service="notify.handy")
    await service(hass, "set_hvac_mode", hvac_mode="dry")
    await entry.runtime_data.climate.async_set_routine("dry", False)
    for _ in range(6):
        await tick(hass, freezer, 5)
    assert hass.states.get(ENTITY).state == "dry" and pushes == []


async def test_the_night_cascade_moves_nothing_without_a_live_sensor_or_when_switched_off(hass, radio, freezer):
    devices(hass)
    freezer.move_to(NOW)
    cascade_entities(hass)
    seen = fans(hass)
    hass.states.async_set("input_datetime.schlaf", "x", {"timestamp": (NOW - timedelta(hours=5)).timestamp()})
    entry = await setup(hass, **CASCADE, cascade_sleep_start="input_datetime.schlaf", cascade_fresh=["sensor.bett"])
    await service(hass, "set_hvac_mode", hvac_mode="cool")
    climate = entry.runtime_data.climate
    focus = State(FOCUS, "on")
    assert climate.routines._sleep_hours(NOW, focus) == 5.0  # from when sleep began, not from the focus
    freezer.move_to(NOW + timedelta(hours=2))
    hass.states.async_set(FOCUS, "on")
    await hass.async_block_till_done()
    assert seen == []  # the sensor at the bed has been silent for two hours
    hass.states.async_set("sensor.bett", "23.1")
    await climate.async_set_routine("cascade", False)
    hass.states.async_set(FOCUS, "off")
    hass.states.async_set(FOCUS, "on")
    await hass.async_block_till_done()
    await climate.routines._async_cascade(dt_util.now())
    assert seen == []  # switched off
    await climate.async_set_routine("cascade", True)
    hass.states.async_set(PERSON, "not_home")
    await climate.routines._async_cascade(dt_util.now())
    assert seen == []  # nobody home
    hass.states.async_set(PERSON, "home")
    await climate.routines._async_cascade(dt_util.now())
    assert seen != []


# Heating lock


async def test_a_dead_room_sensor_in_a_locked_room_is_a_fault_because_frost_goes_unseen(hass, radio, pushes, freezer):  # noqa: F811
    await lock_setup(hass)
    hass.states.async_set(SENSOR, "unavailable")
    await _later(hass, freezer, 16)
    await _later(hass, freezer, 6)
    state = hass.states.get(SZ_ENTITY)
    assert state.state == "off" and state.attributes["frost_active"] is False
    assert {"kind": "sensor"} in state.attributes["faults"]
