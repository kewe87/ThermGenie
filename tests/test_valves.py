"""The room watch finds an open valve that reports closed."""

import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from homeassistant.components.climate import HVACAction, HVACMode

from custom_components.thermgenie.valves import ValveWatch


class States:
    def __init__(self, values=None):
        self.values = values or {}

    def get(self, entity):
        value = self.values.get(entity)
        if value is None:
            return None
        state, unit = value if isinstance(value, tuple) else (value, "W")
        return SimpleNamespace(state=str(state), attributes={"unit_of_measurement": unit})


class Room:
    def __init__(self):
        self.hass = SimpleNamespace(config=SimpleNamespace(language="de"), states=States())
        self.conf = {}
        self.room = "Wohnbereich"
        self.current_temperature = 23.6
        self.current_humidity = 50.0
        self.hvac_mode = HVACMode.HEAT
        self.hvac_action = HVACAction.IDLE
        self.lock = SimpleNamespace(frost_active=False, enabled=False)
        self.pushes, self.logs = [], []

    async def async_log(self, message):
        self.logs.append(message)

    async def async_notify(self, title, message, level=None, extra=None):
        self.pushes.append((title, message))


def _run(room, temps, start=datetime(2026, 11, 21, 22, 35, tzinfo=timezone.utc), humidity=None):
    watch = ValveWatch(room)
    for i, t in enumerate(temps):
        room.current_temperature = t
        if humidity:
            room.current_humidity = humidity[i]
        asyncio.run(watch._async_check_room(start + timedelta(minutes=5 * i)))
    return watch


def test_a_room_that_keeps_warming_while_nothing_heats_is_reported():
    room = Room()
    watch = _run(room, [23.6 + 0.09 * i for i in range(14)])  # like the evening of the firmware update
    assert len(room.pushes) == 1 and "wärmer" in room.pushes[0][1]
    assert "room" in watch.stuck


def test_after_heat_that_flattens_is_not_reported():
    room = Room()
    _run(room, [23.1, 23.3, 23.5, 23.6, 23.6, 23.6, 23.5, 23.5, 23.4, 23.4, 23.3, 23.3])
    assert room.pushes == []


def test_a_shower_is_not_an_open_valve():
    room = Room()
    _run(room, [21.9 + 0.1 * i for i in range(12)], humidity=[47 + 2 * i for i in range(12)])
    assert room.pushes == []


def test_heating_resets_the_watch():
    room = Room()
    watch = ValveWatch(room)
    start = datetime(2026, 11, 21, 22, 0, tzinfo=timezone.utc)
    for i in range(14):
        room.current_temperature = 22.0 + 0.1 * i
        room.hvac_action = HVACAction.HEATING if i == 8 else HVACAction.IDLE
        asyncio.run(watch._async_check_room(start + timedelta(minutes=5 * i)))
    assert room.pushes == []


def test_a_room_warmed_by_its_devices_is_not_reported():
    room = Room()
    room.conf = {"waste_heat_sensors": ["sensor.pc", "sensor.printer"]}
    room.hass.states.values = {"sensor.pc": 130, "sensor.printer": ("0.1", "kW")}
    watch = _run(room, [21.1 + 0.1 * i for i in range(14)])  # the study on Dec 17, 2026
    assert room.pushes == [] and "room" not in watch.stuck


def test_waste_heat_below_the_limit_does_not_hide_an_open_valve():
    room = Room()
    room.conf = {"waste_heat_sensors": ["sensor.pc"], "waste_heat_above": 150.0}
    room.hass.states.values = {"sensor.pc": "unavailable"}
    watch = _run(room, [23.6 + 0.09 * i for i in range(14)])
    assert len(room.pushes) == 1 and "room" in watch.stuck


def test_waste_heat_is_averaged_over_the_window():
    room = Room()
    room.conf = {"waste_heat_sensors": ["sensor.pc"]}
    watch = ValveWatch(room)
    start = datetime(2026, 12, 17, 16, 0, tzinfo=timezone.utc)
    for i in range(14):
        room.current_temperature = 21.0 + 0.1 * i
        room.hass.states.values = {"sensor.pc": 400 if i == 13 else 10}  # switched on only at the very end
        asyncio.run(watch._async_check_room(start + timedelta(minutes=5 * i)))
    assert len(room.pushes) == 1
