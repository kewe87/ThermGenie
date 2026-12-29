"""The thermostat entity of ThermGenie."""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from functools import partial
import inspect
import logging
from math import isfinite
from typing import Any, NotRequired, TypedDict

from homeassistant.components.climate import (
    ATTR_FAN_MODE,
    ATTR_HVAC_MODE,
    DOMAIN as CLIMATE_DOMAIN,
    SERVICE_SET_FAN_MODE,
    SERVICE_SET_HVAC_MODE,
    SERVICE_SET_TEMPERATURE,
    ClimateEntity,
    ClimateEntityFeature,
    HVACAction,
    HVACMode,
)
from homeassistant.const import ATTR_ENTITY_ID, ATTR_TEMPERATURE, STATE_ON, STATE_UNAVAILABLE, STATE_UNKNOWN, UnitOfTemperature
from homeassistant.core import CALLBACK_TYPE, Event, EventStateChangedData, HomeAssistant, State, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.event import async_call_later, async_track_state_change_event, async_track_time_interval
from homeassistant.helpers.restore_state import RestoreEntity
from homeassistant.util import dt as dt_util

from . import ThermGenieConfigEntry
from .comfort import comfort, dew_point, humidex
from .const import (
    AIRING_FREE,
    AIRING_LONG_SEC,
    AIRING_PATIENCE_SEC,
    ASK_ACTION,
    CHILD_LOCK_SUFFIX,
    CLOSE_ABOVE,
    CLOSE_RELEASE,
    CLOSING_SUFFIX,
    COMMAND_TIMEOUT_SEC,
    CONF_COOLER,
    CONF_DEVICE_TEMP,
    CONF_DTEMP,
    CONF_FAN_BOOST,
    CONF_FLOW,
    CONF_HEAT_SOURCE,
    CONF_HEATERS,
    CONF_HOLD_DEVICES,
    CONF_HUMIDITY,
    CONF_INTEGRAL_LIMIT,
    CONF_INTEGRAL_LIMIT_COOL,
    CONF_KD,
    CONF_KD_COOL,
    CONF_KD_HEATERS,
    CONF_KI,
    CONF_KI_COOL,
    CONF_KP,
    CONF_KP_COOL,
    CONF_LEARN,
    CONF_LOCK_FROST_OFF,
    CONF_NOTIFY,
    CONF_OFFSET_MAX,
    CONF_OFFSET_MAX_COOL,
    CONF_OFFSETS,
    CONF_OUTDOOR,
    CONF_OUTDOOR_OFF,
    CONF_OUTDOOR_ON,
    CONF_PERIOD,
    CONF_PRESENCE,
    CONF_QUIET,
    CONF_REFERENCE_COOL,
    CONF_REFERENCE_HEAT,
    CONF_SENSOR,
    CONF_SENSOR_TIMEOUT,
    CONF_TTS,
    CONF_TTS_TARGETS,
    CONF_TUNING,
    CONF_VALVE_CONTROL,
    CONF_VALVE_MAX,
    CONF_VALVES,
    CONF_WINDOW,
    CONF_WINDOW_CLOSE_DELAY,
    CONF_WINDOW_OPEN_DELAY,
    DEFAULT_PRESETS,
    DEFAULTS,
    DEVICE_DOWN_FAULT_SEC,
    DOMAIN,
    EXTERNAL_ALIVE_SEC,
    EXTERNAL_CHANGE,
    EXTERNAL_LOCAL,
    EXTERNAL_REMOTE,
    EXTERNAL_SUFFIX,
    FAN_BOOST_GAP,
    FAN_QUIET_MODES,
    HEAT_AIR_CONDITIONER,
    HEAT_BOTH,
    HEAT_RADIATORS,
    HOLD_WAIT_SEC,
    KNOB_FAR,
    KNOB_WAIT_SEC,
    OPENING_SUFFIX,
    OUTDOOR_HOLD_SEC,
    PRESET_BOOST,
    PRESET_COMFORT,
    PRESET_ECO,
    PRESET_FROST,
    REASON_ACTION,
    REFERENCE_COMFORT,
    REFERENCE_HUMIDEX,
    RESEND_FAULT,
    RESEND_SEC,
    SAFETY_MARGIN,
    SENSOR_GAP_SEC,
    SENSOR_SELECT_SUFFIX,
    SLOW_SENSOR_TIMEOUT_MIN,
    TUNING_AUTOMATIC,
    TUNING_MANUAL,
    WINDOW_GAP_SEC,
)
from .feel import FEELINGS, REASONS, Moment, tendency
from .learning import PhaseTracker
from .lock import HeatLock
from .messages import say
from .regulator import Regulator
from .repairs import async_clear_issues, async_sync_issues
from .routines import Routines
from .valve_control import ValvePlanner
from .valves import ValveWatch

_LOGGER = logging.getLogger(__name__)

OFF = "off"
KEEP = "keep"  # leave the device as it is for now
PROFILE_PRESETS = {
    "heat": (PRESET_FROST, PRESET_ECO, PRESET_COMFORT, PRESET_BOOST),
    "cool": (PRESET_ECO, PRESET_COMFORT, PRESET_BOOST),
}
PRESET_NONE = "none"
PASS_THROUGH = (HVACMode.DRY, HVACMode.FAN_ONLY)
STORE_DELAY_SEC = 30


class Profile(TypedDict):
    """Target and preset of heating or cooling."""

    target: float
    preset: str
    base: NotRequired[float]  # what the preset stands for, the learned feeling sits on top


def feeling_for_step(delta: float) -> str:
    """Up a bit says a bit cool, far up cold; down a bit warm, far down too warm. Knob and voice assistant alike."""
    if abs(delta) < 0.25:
        return "good"
    if delta > 0:
        return "cold" if delta >= KNOB_FAR else "cool"
    return "hot" if delta <= -KNOB_FAR else "warm"


@dataclass
class Device:
    """One radiator valve or air conditioner below the thermostat."""

    entity_id: str
    role: str  # "heat" or "cool"
    offset: float
    kd: float
    regulator: Regulator
    command: float | str | None = None  # last command the device accepted
    last_run: datetime | None = None
    sent_at: datetime | None = None
    last_target: float | None = None
    shut: bool = False  # the room is well past the target, the radiator sits on its lowest setpoint
    opening: str | None = None  # valve control: number entity of the valve opening, None in setpoint mode
    valve: float | None = None  # valve control: wanted opening, None hands the valve back to the device
    regulated: bool = False  # valve control: the room plan decides the opening
    kept: bool = False  # nothing is known about the room yet: setpoint and valve stay as they are
    judged: bool = False  # the device was there at least once since the start
    external: str | None = None  # safety net: number entity that takes the room temperature into the device
    sensor_select: str | None = None  # safety net: select entity of the temperature source of the device
    external_sent: float | None = None
    external_sent_at: datetime | None = None
    answered: bool = True  # the device reported a setpoint since the last command
    resent: int = 0  # commands sent again because the device never answered

    @property
    def closing(self) -> str | None:
        """Return the closing degree that belongs to the opening degree, found by its name.

        An opening degree with a name of its own has no closing degree that could be told from it. Taken
        for both, the opening was sent and right after it 100 minus the opening to the same number.
        """
        if not self.opening or OPENING_SUFFIX not in self.opening:
            return None
        return self.opening.replace(OPENING_SUFFIX, CLOSING_SUFFIX)


# Push only: nothing is polled, and the actions decide for themselves when a device is written.
PARALLEL_UPDATES = 0


async def async_setup_entry(hass: HomeAssistant, entry: ThermGenieConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    """Create the thermostat of a config entry."""
    entry.runtime_data.add(async_add_entities, [ThermGenieClimate(entry)])


def _as_float(state: Any) -> float | None:
    """Return the value of a state, None if there is no usable one."""
    if state is None or state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
        return None
    try:
        value = float(state.state)
    except ValueError:
        return None
    # "nan" and "inf" are numbers for float(): calculated with, they filled every sum to its limit
    return value if isfinite(value) else None


class ThermGenieClimate(ClimateEntity, RestoreEntity):
    """A thermostat over heaters and optionally one cooler, heating or cooling, whichever mode is set."""

    _attr_should_poll = False
    _attr_has_entity_name = True
    _attr_name = None
    _attr_translation_key = "thermgenie"
    # Only the card needs these, the history stays small without them
    # The history keeps what tells how the room went; diagnostics, values that have their own sensor and
    # what changes with every sensor report stay out. Each room wrote about 12 MB of attributes a week
    # into the database before (living room and bath, Dec 2026), most of it valve_control and the
    # time of the last sensor report, which made every update a new attribute row.
    _unrecorded_attributes = frozenset(
        {
            "devices", "profiles", "presets", "routines", "routines_off", "learned_factors", "lock_frost_off", "feel", "aired",
            "valve_control", "sensor_reported", "airing_rise", "guard_last_start", "reference", "faults", "blocked_by",
            "sensor_stale", "room_temperature", "humidex", "comfort_temperature", "dew_point", "tendency",
        }
    )
    # The native names count from Home Assistant 2026.11 on, the old ones for older versions
    _attr_native_temperature_unit = UnitOfTemperature.CELSIUS
    _attr_temperature_unit = UnitOfTemperature.CELSIUS
    _attr_target_temperature_step = 0.5
    _attr_min_temp = 5.0
    _attr_max_temp = 30.0
    _attr_supported_features = (
        ClimateEntityFeature.TARGET_TEMPERATURE
        | ClimateEntityFeature.PRESET_MODE
        | ClimateEntityFeature.TURN_ON
        | ClimateEntityFeature.TURN_OFF
    )

    def __init__(self, entry: ThermGenieConfigEntry) -> None:
        self._entry = entry
        self.conf = {**DEFAULTS, **entry.data, **entry.options}
        self.runtime = entry.runtime_data
        self.runtime.climate = self
        self.room = entry.title
        self._attr_unique_id = entry.entry_id
        self._attr_device_info = entry.runtime_data.device
        self._lock = asyncio.Lock()
        self._devices = [Device(e, "heat", 0.0, 0.0, Regulator(0, 0, 0, 0, 0)) for e in self.conf.get(CONF_HEATERS, [])]
        if self.conf.get(CONF_COOLER):
            self._devices.append(Device(self.conf[CONF_COOLER], "cool", 0.0, 0.0, Regulator(0, 0, 0, 0, 0)))
        for device in self._devices:
            if device.role == "heat":
                device.opening = self.conf.get(CONF_VALVE_CONTROL, {}).get(device.entity_id)
        self._tune_devices()
        self._roles = {d.role for d in self._devices}
        self._planner = ValvePlanner(self.runtime.model)

        self._mode = HVACMode.OFF
        self._resting_profile = "heat" if "heat" in self._roles else "cool"
        self._profiles: dict[str, Profile] = {
            "heat": {"target": self.conf["heat_comfort"], "preset": PRESET_COMFORT},
            "cool": {"target": self.conf["cool_comfort"], "preset": PRESET_COMFORT},
        }
        self._window_open = False
        self._window_since: datetime | None = None  # open since, None if closed or not known after a restart
        self._window_timer: CALLBACK_TYPE | None = None
        self._aired: tuple[datetime, float, float] | None = None  # closed at, room then, target then
        self._outdoor_blocked = False
        self._outdoor_since: tuple[bool, datetime] | None = None
        self._stale = False
        self._sensor_awaited = False  # just started and the room sensor has not reported yet
        self._known: dict[str, tuple[datetime, float]] = {}  # the last reference per role, bridges a short gap
        self._started = dt_util.utcnow()
        self._broken: set[str] = set()  # steps of the regulation that failed with an error of our own
        self._issues: set[str] = set()  # kinds of faults shown as repair issues
        self.mode_since = dt_util.utcnow()
        self.routines = Routines(self)
        self.lock = HeatLock(self)
        self.valves = ValveWatch(self)
        self._hold_timer: CALLBACK_TYPE | None = None
        self._phase = PhaseTracker()
        self.wellbeing = False  # Thermal Wellbeing: the target follows how people feel
        self._reached_since: float | None = None
        self._tendency = "holding"
        self._knob_timer: CALLBACK_TYPE | None = None
        self._knob_turn = 0.0

    def _heat_source(self) -> str:
        """Return what heats. An air conditioner that cannot heat leaves it to the radiators."""
        source: str = self.conf[CONF_HEAT_SOURCE]
        if source != HEAT_RADIATORS and not any(d.role == "heat" for d in self._devices):
            return HEAT_RADIATORS
        for device in self._devices:
            state = self.hass.states.get(device.entity_id) if device.role == "cool" else None
            if state is not None and "heat" not in (state.attributes.get("hvac_modes") or []):
                return HEAT_RADIATORS
        return source

    def _acts(self, device: Device) -> bool:
        """Return whether a device works in the current mode."""
        role = self._mode_role()
        if role != "heat":
            return device.role == role
        source = self._heat_source()
        return source == HEAT_BOTH or (device.role == "cool") == (source == HEAT_AIR_CONDITIONER)

    def _tune_devices(self) -> None:
        """Hand the settings to the devices. What a regulator has summed up so far stays."""
        conf = self.conf
        for device in self._devices:
            regulator = device.regulator
            if device.role == "heat":
                device.offset = conf.get(CONF_OFFSETS, {}).get(device.entity_id, 0.0)
                device.kd = conf.get(CONF_KD_HEATERS, {}).get(device.entity_id, conf[CONF_KD])
                kp, ki = self.tuned_gains
                regulator.kp, regulator.ki, regulator.offset_max, regulator.integral_limit = kp, ki, conf[CONF_OFFSET_MAX], conf[CONF_INTEGRAL_LIMIT]
            else:
                device.kd = conf[CONF_KD_COOL]
                regulator.kp, regulator.ki, regulator.offset_max, regulator.integral_limit = conf[CONF_KP_COOL], conf[CONF_KI_COOL], conf[CONF_OFFSET_MAX_COOL], conf[CONF_INTEGRAL_LIMIT_COOL]
            regulator.kd = device.kd

    def _tuning_base(self) -> tuple[str, float, float]:
        """Return what a measurement of the optimizer depends on."""
        return self.conf[CONF_TUNING], self.conf[CONF_KP], self.conf[CONF_KI]

    @property
    def tuned_gains(self) -> tuple[float, float]:
        """Return kp and ki of the heating. Only automatic tuning touches what the user set."""
        kp, ki = self.conf[CONF_KP], self.conf[CONF_KI]
        if self.conf[CONF_TUNING] != TUNING_AUTOMATIC:
            return kp, ki
        optimizer = self.runtime.optimizer
        return round(kp * optimizer.kp_factor, 4), round(ki * optimizer.ki_factor, 4)

    async def async_settings_changed(self) -> None:
        """Take over settings changed on the device page while running."""
        before = self._tuning_base()
        self.conf.update({**DEFAULTS, **self._entry.data, **self._entry.options})
        if self._tuning_base() != before:
            self.runtime.optimizer.restart()
        self._tune_devices()
        for name, profile in self._profiles.items():
            profile["target"] = self.conf.get(f"{name}_{profile['preset']}", profile["target"])
        self.routines.settings_changed()
        if not await self.lock.check():
            await self._async_regulate(force=True)

    # Properties

    @property
    def profile(self) -> str:
        """Return the settings in use: those of the running mode, while off those of the last one."""
        return self._mode_role() or self._resting_profile

    @property
    def devices(self) -> list[Device]:
        return self._devices

    @property
    def sensor_stale(self) -> bool:
        return self._sensor_stale

    @property
    def _sensor_stale(self) -> bool:
        return self._stale

    @_sensor_stale.setter
    def _sensor_stale(self, stale: bool) -> None:
        """Log once when the room sensor goes silent and once when it is back, not every round."""
        if stale != self._stale:
            if stale:
                _LOGGER.warning("%s: room sensor %s went silent, the devices regulate on their own", self.entity_id, self.conf[CONF_SENSOR])
            else:
                _LOGGER.info("%s: room sensor %s is back", self.entity_id, self.conf[CONF_SENSOR])
        self._stale = stale

    @property
    def blocked_by(self) -> str | None:
        return self._blocked_by()

    @property
    def window_entity(self) -> str | None:
        return self.conf.get(CONF_WINDOW)

    @property
    def cool_target(self) -> float:
        return self._profiles["cool"]["target"]

    def window_is_open(self) -> bool:
        return self._window_open

    def _cooler_modes(self) -> list[HVACMode]:
        """Return what the cooler offers besides cooling. Before it is up both count, so a restored mode survives."""
        state = self.hass.states.get(self.conf[CONF_COOLER]) if self.conf.get(CONF_COOLER) else None
        known = state.attributes.get("hvac_modes") if state else None
        return [m for m in PASS_THROUGH if not known or m in known]

    @property
    def hvac_modes(self) -> list[HVACMode]:
        """Return the modes of the devices. One mode at a time keeps heating and cooling apart."""
        modes = [HVACMode.OFF]
        if "heat" in self._roles:
            modes.append(HVACMode.HEAT)
        if "cool" in self._roles:
            modes.append(HVACMode.COOL)
            modes.extend(self._cooler_modes())
        return modes

    @property
    def hvac_mode(self) -> HVACMode:
        return self._mode

    @property
    def active_target(self) -> float:
        """Return the setpoint of the profile in use. It waits there while the thermostat is off."""
        return self._profiles[self.profile]["target"]

    @property
    def active_preset(self) -> str:
        return self._profiles[self.profile]["preset"]

    @property
    def native_target_temperature(self) -> float | None:
        """Off means off, there is no target. Only a frost break has one."""
        if self.lock.frost_active:
            frost_off: float = self.conf[CONF_LOCK_FROST_OFF]
            return frost_off
        return None if self._mode == HVACMode.OFF else self.active_target

    target_temperature = native_target_temperature

    @property
    def preset_modes(self) -> list[str]:
        return [PRESET_NONE, *PROFILE_PRESETS[self.profile]]

    @property
    def preset_mode(self) -> str | None:
        return None if self._mode == HVACMode.OFF else self.active_preset

    @property
    def native_current_temperature(self) -> float | None:
        return self._reference(self.profile)

    current_temperature = native_current_temperature

    @property
    def current_humidity(self) -> float | None:
        return self._humidity()

    @property
    def hvac_action(self) -> HVACAction:
        if self.lock.frost_active:
            return HVACAction.HEATING
        if self._mode == HVACMode.OFF:
            return HVACAction.OFF
        if self._blocked_by():
            return HVACAction.IDLE
        if self._mode == HVACMode.DRY:
            return HVACAction.DRYING
        if self._mode == HVACMode.FAN_ONLY:
            return HVACAction.FAN
        working = HVACAction.HEATING if self._mode == HVACMode.HEAT else HVACAction.COOLING
        role = self._mode.value
        # Under valve control the opening ThermGenie gives is what heats: a TRVZB driven by its opening degree
        # reports idle with the valve wide open, and the room watch then took a heated bath for an open valve
        driven = {d.entity_id: o for d in self._valve_devices if self._acts(d) and not d.kept and (o := self._planner.last_valve if d.regulated else d.valve) is not None}
        if self._mode == HVACMode.HEAT and any(o > 0 for o in driven.values()):
            return working
        reported = {s.attributes.get("hvac_action") for d in self._devices if self._acts(d) and d.entity_id not in driven and (s := self.hass.states.get(d.entity_id))}
        if self._mode == HVACMode.HEAT and driven and not reported - {None}:
            return HVACAction.IDLE  # every valve under valve control is closed
        if reported - {None}:
            return working if working in reported else HVACAction.IDLE
        room = self._reference(role)
        if room is None:
            return HVACAction.IDLE
        return working if (self.active_target - room) * (1 if role == "heat" else -1) > 0 else HVACAction.IDLE

    def comfort_values(self) -> dict[str, float | None]:
        """Return what the integration calculates from temperature and humidity."""
        temperature = self.real_temperature()
        humidity = self._humidity()
        if temperature is None or not humidity:
            return {"humidex": None, "comfort_temperature": None, "dew_point": None}
        dew = dew_point(temperature, humidity)
        return {"humidex": round(humidex(temperature, humidity), 2), "comfort_temperature": comfort(temperature, dew), "dew_point": round(dew, 2)}

    @callback
    def _async_write_ha_state(self) -> None:
        """Write the state, tell the helpers and keep the repair issues in step with the faults."""
        super()._async_write_ha_state()
        self.runtime.updated()
        self._issues = async_sync_issues(self.hass, self._entry.entry_id, self.room, self.faults, self._issues)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        active = [d.command for d in self._devices if self._active_role() and self._acts(d) and isinstance(d.command, float)]
        reported = self._last_report(self.conf[CONF_SENSOR], self.conf.get(CONF_HUMIDITY))
        attributes = {
            "profile": self.profile,
            "blocked_by": self._blocked_by(),
            "sensor_stale": self._sensor_stale,
            "faults": self.faults,
            "recovering": self.recovering,
            "airing_rise": self.runtime.airing.rate,
            "sensor_reported": reported.isoformat() if reported else None,
            "heat_lock": self.lock.enabled,
            "frost_active": self.lock.frost_active,
            "room_temperature": self.real_temperature(),
            **self.comfort_values(),
            "regulated_target_temperature": active[-1] if active else None,
            "devices": {
                d.entity_id: {
                    "role": d.role,
                    "offset": d.offset,
                    "command": d.command,
                    "d_offset": round(d.regulator.d_offset, 2),
                    "integral": round(d.regulator.integral, 2),
                    "available": self._device_state(d) is not None,
                }
                for d in self._devices
            },
            "profiles": self._profiles,
            "presets": {k: self.conf[k] for k in DEFAULT_PRESETS},
            "routines": self.routines.status(dt_util.utcnow()),
            "routines_off": sorted(self.routines.off),
            "reference": self.conf[CONF_REFERENCE_COOL if self.profile == "cool" else CONF_REFERENCE_HEAT],
            "guard_last_start": self.routines.guard_last,
        }
        if self._aired is not None:  # the gentle way back after airing must survive a restart
            closed_at, start, target = self._aired
            attributes["aired"] = [closed_at.isoformat(), start, target]
        if self.lock.enabled:
            attributes["lock_frost_off"] = self.conf[CONF_LOCK_FROST_OFF]
        if self.conf[CONF_LEARN]:
            attributes["learned_factors"] = self.runtime.learner.factors
        if (valves := self.valve_status()) is not None:
            attributes["valve_control"] = valves
        attributes["wellbeing"] = self.wellbeing
        attributes["tendency"] = self.tendency
        attributes["feel"] = self.runtime.feel.status(self._moment())
        return attributes

    # Life cycle

    async def async_added_to_hass(self) -> None:
        """Restore the state and start listening."""
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        try:
            self._restore(last)
        except Exception:
            # What an older version or a damaged file left behind must not keep the thermostat from starting
            _LOGGER.exception("%s: the last state could not be read in full, the rest starts fresh. Please report this", self.entity_id)
        self._find_safety_net()
        self._read_window(last)
        self._enforce_modes()

        watch = [self.conf[CONF_SENSOR]]
        if self.conf.get(CONF_HUMIDITY):
            watch.append(self.conf[CONF_HUMIDITY])
        self.async_on_remove(async_track_state_change_event(self.hass, watch, self._on_sensor))
        self.async_on_remove(async_track_state_change_event(self.hass, [d.entity_id for d in self._devices], self._on_device))
        if self.conf.get(CONF_WINDOW):
            self.async_on_remove(async_track_state_change_event(self.hass, [self.conf[CONF_WINDOW]], self._on_window))
        self.async_on_remove(async_track_time_interval(self.hass, self._on_cycle, timedelta(minutes=self.conf[CONF_PERIOD])))
        self.async_on_remove(self._cancel_window_timer)
        self.async_on_remove(self._cancel_hold_timer)
        self.async_on_remove(self._cancel_knob_timer)
        self.async_on_remove(lambda: async_clear_issues(self.hass, self._entry.entry_id, self._issues))
        if valves := list(self.conf.get(CONF_VALVES, {}).values()):
            self.async_on_remove(async_track_state_change_event(self.hass, valves, self._on_valve))
        self.async_on_remove(self.hass.bus.async_listen("mobile_app_notification_action", self._on_push_answer))
        self.async_on_remove(self.hass.bus.async_listen("mobile_app_notification_action", self._on_push_reason))
        self.routines.start()
        self.lock.start()
        self.hass.async_create_task(self._async_first_run())

    async def _async_first_run(self) -> None:
        if self.active_preset != PRESET_NONE:
            await self.routines.async_apply_sleep()
        if not await self.lock.check():
            await self._async_regulate(force=True)

    def _restore(self, last: State | None) -> None:
        if last is None:
            return
        if last.state in (HVACMode.HEAT, HVACMode.COOL, HVACMode.OFF, *PASS_THROUGH):
            self._mode = HVACMode(last.state)
        for name, saved in (last.attributes.get("profiles") or {}).items():
            if name in self._profiles and saved.get("target") is not None:
                preset = saved.get("preset", PRESET_NONE)
                # A preset follows its value in the settings, that may have changed
                target = self.conf.get(f"{name}_{preset}", saved["target"])
                self._profiles[name] = {"target": target, "preset": preset, "base": saved.get("base", target)}
        if last.attributes.get("profile") in self._roles:
            self._resting_profile = last.attributes["profile"]
        self._outdoor_blocked = last.attributes.get("blocked_by") == "outdoor"
        self.routines.guard_last = last.attributes.get("guard_last_start")
        self.routines.off = set(last.attributes.get("routines_off") or [])
        self.routines.air_running = bool((last.attributes.get("routines") or {}).get("air"))
        self.routines.resume_boost((last.attributes.get("routines") or {}).get("boost_until"))
        self.routines.resume_cycle(last.last_updated)
        self.lock.frost_active = bool(last.attributes.get("frost_active"))
        self.wellbeing = bool(last.attributes.get("wellbeing"))
        try:
            aired = last.attributes.get("aired")
            if aired and (closed_at := dt_util.parse_datetime(str(aired[0]))) is not None:
                self._aired = (closed_at, float(aired[1]), float(aired[2]))
        except (IndexError, TypeError, ValueError):
            self._aired = None  # not readable: the room is simply heated the plain way
        for device in self._devices:
            saved = (last.attributes.get("devices") or {}).get(device.entity_id) or {}
            device.regulator.integral = saved.get("integral", 0.0)

    # Inputs

    def real_temperature(self) -> float | None:
        """Return the measured air temperature."""
        return _as_float(self.hass.states.get(self.conf[CONF_SENSOR]))

    def _humidity(self) -> float | None:
        entity = self.conf.get(CONF_HUMIDITY)
        if not entity:
            return None
        reported = self._last_report(entity, self.conf[CONF_SENSOR])
        if reported and (dt_util.utcnow() - reported).total_seconds() / 60 > SLOW_SENSOR_TIMEOUT_MIN:
            return None
        value = _as_float(self.hass.states.get(entity))
        # A humidity that cannot be (a glitch below zero) has no dew point, the calculation raised an error
        return value if value is not None and 0.0 < value <= 100.0 else None

    def _last_report(self, entity: str, partner: str | None) -> datetime | None:
        """Return when a sensor last reported.

        Radio sensors often only report changes. A calm value still counts as
        alive as long as another value of the same device keeps reporting.
        """
        state = self.hass.states.get(entity)
        other = self.hass.states.get(partner) if partner else None
        if state is None or partner is None or other is None:
            return state.last_reported if state else None
        registry = er.async_get(self.hass)
        first, second = registry.async_get(entity), registry.async_get(partner)
        if first and second and first.device_id and first.device_id == second.device_id:
            return max(state.last_reported, other.last_reported)
        return state.last_reported

    def _reference(self, role: str) -> float | None:
        """Return the value the room is regulated on. Without humidity that is the plain temperature."""
        temperature = self.real_temperature()
        kind = self.conf[CONF_REFERENCE_COOL if role == "cool" else CONF_REFERENCE_HEAT]
        humidity = self._humidity()
        if temperature is None or not humidity:
            return temperature
        if kind == REFERENCE_HUMIDEX:
            return round(humidex(temperature, humidity), 2)
        if kind == REFERENCE_COMFORT:
            return comfort(temperature, dew_point(temperature, humidity))
        return temperature

    def _fresh_reference(self, role: str, now: datetime) -> float | None:
        """Return the reference for regulating, None if the sensor went silent.

        A sensor that is away for a moment is no outage. Whenever Home Assistant or the radio started
        again the sensor was missing for a few seconds, the room counted as without a sensor at once and
        the valves were handed to the devices wide open until the next round, eight to eleven times a
        week per room. Now the last value stands in for a short gap, and right after a start, with
        nothing known yet, the devices are left as they are until the sensor reports.
        """
        reported = self._last_report(self.conf[CONF_SENSOR], self.conf.get(CONF_HUMIDITY))
        age = (now - reported).total_seconds() / 60 if reported else 0
        value = self._reference(role)
        self._sensor_awaited = False
        if value is not None:
            self._sensor_stale = age > self.conf[CONF_SENSOR_TIMEOUT]
            if self._sensor_stale:
                return None
            self._known[role] = (now, value)
            return value
        known = self._known.get(role)
        if known is not None and (now - known[0]).total_seconds() <= SENSOR_GAP_SEC:
            self._sensor_stale = False
            return known[1]
        self._sensor_awaited = known is None and (now - self._started).total_seconds() <= SENSOR_GAP_SEC
        self._sensor_stale = not self._sensor_awaited
        return None

    def _watch_sensor(self, now: datetime) -> None:
        """Look whether the room sensor is alive, also while nothing is regulated on it.

        Only the way to a setpoint looked at it. Off, with the window open or on a warm day a sensor
        that died showed no fault, one that came back did not end its fault, and the frost watch of a
        locked room went blind without a word.
        """
        self._fresh_reference(self.profile, now)

    def _read_window(self, last: State | None = None) -> None:
        """Read the window contact at the start. One that does not answer yet is taken as it was last seen."""
        entity = self.conf.get(CONF_WINDOW)
        state = self.hass.states.get(entity) if entity else None
        if entity and (state is None or state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN)):
            self._window_open = last is not None and last.attributes.get("blocked_by") == "window"
            self._await_window()
            return
        self._window_open = state is not None and state.state == STATE_ON

    def _enforce_modes(self) -> None:
        """A device may be gone from the settings since the mode was saved."""
        if self._mode not in self.hvac_modes:
            self._set_mode(HVACMode.OFF)

    def _set_mode(self, mode: HVACMode) -> None:
        if mode != self._mode:
            self.mode_since = dt_util.utcnow()
        self._mode = mode
        self._resting_profile = self._mode_role() or self._resting_profile

    def _update_outdoor(self, now: datetime) -> None:
        """Block heating on warm days, with hysteresis and a hold time."""
        entity = self.conf.get(CONF_OUTDOOR)
        state = self.hass.states.get(entity) if entity else None
        if state and (now - state.last_reported).total_seconds() / 60 > SLOW_SENSOR_TIMEOUT_MIN:
            # Nobody knows how warm it is now, so the room decides again
            self._outdoor_blocked = False
            self._outdoor_since = None
            return
        value = _as_float(state) if state else None
        if value is None:
            self._outdoor_since = None
            return
        if value > self.conf[CONF_OUTDOOR_OFF]:
            wanted = True
        elif value < self.conf[CONF_OUTDOOR_ON]:
            wanted = False
        else:
            self._outdoor_since = None
            return
        if wanted == self._outdoor_blocked:
            self._outdoor_since = None
        elif self._outdoor_since is None or self._outdoor_since[0] != wanted:
            self._outdoor_since = (wanted, now)
        elif (now - self._outdoor_since[1]).total_seconds() >= OUTDOOR_HOLD_SEC:
            self._outdoor_blocked = wanted
            self._outdoor_since = None

    @property
    def warm_outside(self) -> bool:
        return self._outdoor_blocked

    def _blocked_by(self) -> str | None:
        if self._mode == HVACMode.HEAT and self._outdoor_blocked:
            return "outdoor"
        if self._mode != HVACMode.OFF and self._window_open:
            return "window"
        return None

    def _mode_role(self) -> str | None:
        if self._mode == HVACMode.HEAT:
            return "heat"
        if self._mode == HVACMode.OFF:
            return None
        return "cool"

    def _active_role(self) -> str | None:
        """Return the role that may run now, None if everything stays off."""
        return None if self._blocked_by() else self._mode_role()

    def role_is_running(self, role: str) -> bool:
        """Return whether a device of this role accepted its command."""
        return self._mode_role() in (None, role) and any(d.role == role and d.command not in (None, OFF) for d in self._devices)

    # Events

    @callback
    def _on_sensor(self, event: Event[EventStateChangedData]) -> None:
        old = event.data["old_state"]
        new = event.data["new_state"]
        gone = (None, STATE_UNAVAILABLE, STATE_UNKNOWN)
        if new is not None and new.state not in gone and (old is None or old.state in gone):
            self.hass.async_create_task(self._async_regulate())  # it is back: do not wait for the next round
        else:
            self.async_write_ha_state()

    @callback
    def _on_device(self, event: Event[EventStateChangedData]) -> None:
        """A device came back from the dead or was changed by hand: bring it in line right away."""
        old = event.data["old_state"]
        new = event.data["new_state"]
        if old is not None and new is not None and (old.state, old.attributes.get(ATTR_TEMPERATURE)) != (new.state, new.attributes.get(ATTR_TEMPERATURE)):
            for device in self._devices:
                if device.entity_id == event.data["entity_id"]:
                    device.answered = True
                    if not self._changed_by_hand(device, new):
                        device.resent = 0
        if new is None or new.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
            self.async_write_ha_state()
        elif old is None or old.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
            self.hass.async_create_task(self._async_regulate(force=True))
        elif (turn := self._knob(event.data["entity_id"], old, new)) is not None:
            self._on_knob(turn)
        elif (self.lock.enabled or self.conf[CONF_HOLD_DEVICES]) and (old.state, old.attributes.get(ATTR_TEMPERATURE)) != (new.state, new.attributes.get(ATTR_TEMPERATURE)):
            self._hold_devices()
        if new is not None and self._device_changed_by_hand(event.data["entity_id"], new):
            self.runtime.optimizer.observer.abort()

    def _device_changed_by_hand(self, entity_id: str, state: State) -> bool:
        """Return whether a device differs from its command although it had the time to take it."""
        if state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
            return False
        for device in self._devices:
            if device.entity_id == entity_id:
                settled = device.sent_at is None or (dt_util.utcnow() - device.sent_at).total_seconds() >= HOLD_WAIT_SEC
                return settled and self._changed_by_hand(device, state)
        return False

    def _changed_by_hand(self, device: Device, state: State) -> bool:
        """Compare a device with its last command."""
        if device.command is None:
            return False
        attributes = state.attributes
        if device.command == OFF:
            if HVACMode.OFF in (attributes.get("hvac_modes") or []):
                return state.state != HVACMode.OFF
            return bool(attributes.get(ATTR_TEMPERATURE) != attributes.get("min_temp", self.min_temp))
        if isinstance(device.command, str):
            return state.state != device.command
        temperature = attributes.get(ATTR_TEMPERATURE)
        # A device may round a command to its own steps
        off_by = abs(temperature - device.command) if temperature is not None else 0
        return state.state != (self._mode_role() or device.role) or bool(off_by > (attributes.get("target_temp_step") or 0.5) / 2 + 0.01)

    def _resend_lost(self, device: Device, state: State, now: datetime) -> None:
        """A radio command can get lost on its way: the device never reports it back and shows its old value.

        Then it is sent again. A device that keeps ignoring its commands is a fault the card shows.
        A setpoint turned by hand is reported, so it is never taken for a lost command.
        """
        if device.answered or device.sent_at is None or (now - device.sent_at).total_seconds() < RESEND_SEC:
            return
        if not self._changed_by_hand(device, state):
            device.answered, device.resent = True, 0  # it took it, the value was already there
            return
        device.resent += 1
        device.command = None
        _LOGGER.info("%s: %s did not take its command, sending again (%s)", self.entity_id, device.entity_id, device.resent)
        if device.resent == RESEND_FAULT:
            self.hass.async_create_task(self.async_log(say(self.hass, "device_deaf", device=self.device_name(device))))

    @property
    def faults(self) -> list[dict[str, Any]]:
        """Everything that keeps the room from being regulated as it should, for the card and the problem sensor."""
        found: list[dict[str, Any]] = []
        if self._broken:
            found.append({"kind": "internal"})
        if self._sensor_stale:
            found.append({"kind": "sensor"})
        now = dt_util.utcnow()
        if self._window_lost(now):
            found.append({"kind": "window"})
        for device in self._devices:
            if self._device_state(device) is None:
                state = self.hass.states.get(device.entity_id)
                if state is None or (now - state.last_changed).total_seconds() >= DEVICE_DOWN_FAULT_SEC:
                    found.append({"kind": "device", "device": self.device_name(device)})
            elif device.resent >= RESEND_FAULT:
                found.append({"kind": "command", "device": self.device_name(device)})
        planner = getattr(self, "_planner", None)
        if planner is not None and planner.no_heat and self._valve_devices:
            found.append({"kind": "no_heat"})
        for entity_id in self.valves.stuck:
            if entity_id == "room":
                found.append({"kind": "room"})
            else:
                state = self.hass.states.get(entity_id)
                found.append({"kind": "valve", "device": state.name if state else entity_id})
        return found

    @callback
    def _hold_devices(self) -> None:
        """Set back what was changed by hand. Soon after a command a device may still report the old value, and the radio has a budget, so that waits."""
        now = dt_util.utcnow()
        wait = 0.0
        changed = False
        for device in self._devices:
            state = self._device_state(device)
            if state is None or not self._changed_by_hand(device, state):
                continue
            remaining = HOLD_WAIT_SEC - (now - device.sent_at).total_seconds() if device.sent_at else 0
            if remaining > 0:
                wait = max(wait, remaining)
                continue
            device.command = None
            device.sent_at = now
            changed = True
            self.hass.async_create_task(self.async_log(say(self.hass, "device_held", device=self.device_name(device))))
        if changed:
            self.hass.async_create_task(self._async_regulate(force=True))
        if wait and self._hold_timer is None:
            self._hold_timer = async_call_later(self.hass, wait, self._on_hold_timer)

    @callback
    def _on_hold_timer(self, _now: datetime) -> None:
        self._hold_timer = None
        self._hold_devices()

    def _knob(self, entity_id: str, old: State, new: State) -> float | None:
        """In Thermal Wellbeing a thermostat turned by hand is an answer: return how far it was turned from its command."""
        if not self.wellbeing or self.lock.enabled or self._mode == HVACMode.OFF:
            return None
        if old.attributes.get(ATTR_TEMPERATURE) == new.attributes.get(ATTR_TEMPERATURE) or new.state != old.state:
            return None
        if new.state != HVACMode.HEAT:
            # A thermostat that fell into its own mode (auto runs its built-in schedule) changes
            # its setpoint by itself: that is nobody turning the knob
            return None
        for device in self._devices:
            if device.entity_id != entity_id or device.role != "heat" or isinstance(device.command, str) or device.command is None:
                continue
            if device.sent_at is not None and (dt_util.utcnow() - device.sent_at).total_seconds() < HOLD_WAIT_SEC:
                return None  # still taking our own command
            temperature = new.attributes.get(ATTR_TEMPERATURE)
            if temperature is None:
                return None
            turn = temperature - device.command
            return turn if abs(turn) > (new.attributes.get("target_temp_step") or 0.5) / 2 else None
        return None

    @callback
    def _on_knob(self, turn: float) -> None:
        """Wait until the turning stops, a knob moves in steps."""
        self._knob_turn = turn
        self._cancel_knob_timer()
        self._knob_timer = async_call_later(self.hass, KNOB_WAIT_SEC, self._on_knob_timer)

    async def _on_knob_timer(self, _now: datetime) -> None:
        self._knob_timer = None
        feeling = feeling_for_step(self._knob_turn) if self._knob_turn else "warm"
        for device in self._devices:
            device.command = None  # the knob goes back to where the room wants it
        await self.async_log(say(self.hass, "feel_knob", feeling=say(self.hass, f"feel_{feeling}")))
        await self.async_feel(feeling, "device")

    @callback
    def _cancel_knob_timer(self) -> None:
        if self._knob_timer:
            self._knob_timer()
            self._knob_timer = None

    @callback
    def _cancel_hold_timer(self) -> None:
        if self._hold_timer:
            self._hold_timer()
            self._hold_timer = None

    async def _on_valve(self, event: Event[EventStateChangedData]) -> None:
        await self.valves.async_check()
        self.async_write_ha_state()

    @callback
    def _on_window(self, event: Event[EventStateChangedData]) -> None:
        old = event.data["old_state"]
        new = event.data["new_state"]
        if new is None or new.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
            # A contact that is away for a moment says nothing. Taken as closed, a window open during a
            # restart of the radio had the room heated again until the contact was back.
            self._await_window()
            return
        if old is not None and old.state == new.state:
            # Only an attribute changed (signal, battery, how sure the value is): the window is where it
            # was. Taken as news, it started the delay again and had everything sent anew after it.
            return
        self._cancel_window_timer()
        wanted = new.state == STATE_ON
        delay = self.conf[CONF_WINDOW_OPEN_DELAY] if wanted else self.conf[CONF_WINDOW_CLOSE_DELAY]

        @callback
        def _apply(_now: datetime) -> None:
            self._window_timer = None
            if self._window_open and not wanted:
                self._start_recovery(dt_util.utcnow())
            elif wanted:
                self._aired = None
                self.runtime.airing.cancel()
                self._window_since = new.last_changed
            self._window_open = wanted
            self.hass.async_create_task(self._async_regulate(force=True))

        self._window_timer = async_call_later(self.hass, delay, _apply)

    def _await_window(self) -> None:
        """The contact is away while the window counts as open: that holds for half an hour, not for ever.

        A contact with an empty battery would otherwise keep the room cold until somebody noticed.
        """
        if not self._window_open or self._window_timer is not None:
            return  # nothing to hold, or the contact had already said where it is going

        @callback
        def _give_up(_now: datetime) -> None:
            self._window_timer = None
            _LOGGER.warning("%s: the window contact has been away for %d minutes, the window counts as closed", self.entity_id, WINDOW_GAP_SEC // 60)
            self._start_recovery(dt_util.utcnow())
            self._window_open = False
            self.hass.async_create_task(self._async_regulate(force=True))

        self._window_timer = async_call_later(self.hass, WINDOW_GAP_SEC, _give_up)

    def _window_lost(self, now: datetime) -> bool:
        """Return whether the window contact has been away for too long to be a restart."""
        entity = self.conf.get(CONF_WINDOW)
        if not entity:
            return False
        state = self.hass.states.get(entity)
        if state is None:
            return (now - self._started).total_seconds() >= WINDOW_GAP_SEC
        return state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN) and (now - state.last_changed).total_seconds() >= WINDOW_GAP_SEC

    def _start_recovery(self, now: datetime) -> None:
        """After airing the room warms up gently instead of at full power.

        The air cooled much more than the walls and the furniture, which warm it again
        on their own. Chasing the target at once would open the radiators wide and their
        afterglow would carry the room far beyond it. That holds for a short airing only: after
        half an hour the walls are cold too, and a bathroom aired for 95 minutes stayed cold for
        as long as the gentle way took.
        """
        since, self._window_since = self._window_since, None
        room = self.real_temperature()
        target = self.active_target
        if since is not None and (now - since).total_seconds() > AIRING_LONG_SEC:
            self._aired = None
            return
        if room is None or self._mode_role() != "heat" or room >= target - AIRING_FREE:
            self._aired = None
            return
        self._aired = (now, room, target)

    def _control_target(self, now: datetime) -> float:
        """The target the heating regulation chases: the setpoint, or a gentle ramp to it after airing."""
        target = self.active_target
        if self._aired is None:
            return target
        closed_at, start, aired_target = self._aired
        room = self.real_temperature()
        ramp = start + self.runtime.airing.rate * (now - closed_at).total_seconds() / 3600.0
        if target != aired_target:
            if not self.wellbeing:
                self._aired = None  # a new setpoint ends the gentle way back
                return target
            # In Thermal Wellbeing the target moves by itself with the hour and the weather: that is no new
            # wish, the gentle way back goes on towards it. An answer is one and ends it in async_feel.
            self._aired = (closed_at, start, target)
        if (now - closed_at).total_seconds() > AIRING_PATIENCE_SEC:
            self._aired = None  # long enough: the walls did not bring it back
            return target
        if ramp >= target or (room is not None and room >= target):
            self._aired = None  # arrived: watch the afterglow and learn from it
            self.runtime.airing.arrived(now.timestamp(), target, room if room is not None else target, self._airing_wish())
            self._save_learned()  # the watch runs for 90 minutes, a restart must not end it
            return target
        return ramp

    def _airing_wish(self) -> float:
        """Return what was asked for, a change of it ends watching the afterglow after airing.

        In Thermal Wellbeing the target moves by itself with the hour and the weather, in the living
        room about every two and a half hours. Taken as a new setpoint that threw nearly every
        measurement away and the rise after airing was never learned there. What was asked for is
        the preset the target sits on; an answer is a wish as well and ends the watch in async_feel.
        """
        return self._base() if self.wellbeing else self.active_target

    @property
    def recovering(self) -> bool:
        return self._aired is not None

    @callback
    def _cancel_window_timer(self) -> None:
        if self._window_timer:
            self._window_timer()
            self._window_timer = None

    async def _on_cycle(self, now: datetime) -> None:
        """One round. Every step stands for itself, an error in one must not keep the others from running."""
        broken = set(self._broken)
        await self._async_step("regulation", self._async_regulate)
        await self._async_step("routines", lambda: self.routines.async_cycle(dt_util.utcnow()))
        await self._async_step("heat lock", self.lock.check)
        await self._async_step("valve watch", self.valves.async_check)
        await self._async_step("learning from phases", self._track_phase)
        await self._async_step("room model", self._track_valves)
        await self._async_step("airing", self._track_airing)
        await self._async_step("feeling", self._async_ask_feeling)
        if self._broken != broken:
            self.async_write_ha_state()  # the fault shows, or is gone, with this round

    async def _async_step(self, name: str, step: Callable[[], Any]) -> bool:
        """Run one step of the regulation. An error of our own is logged once and shown as a fault, never passed on.

        Without this a single error ended the round where it happened, every round again: the valves
        after it got no command, nothing was learned, and nobody saw it but the log.
        """
        try:
            result = step()
            if inspect.isawaitable(result):
                await result
        except Exception:
            if name not in self._broken:
                _LOGGER.exception("%s: %s failed, the rest goes on. Please report this", self.entity_id, name)
            self._broken.add(name)
            return False
        self._broken.discard(name)
        return True

    def _track_airing(self) -> None:
        if self.runtime.airing.observe(dt_util.utcnow().timestamp(), self.real_temperature(), self.active_target, self._airing_wish()):
            self._save_learned()

    def _flow(self) -> float | None:
        entity = self.conf.get(CONF_FLOW)
        return _as_float(self.hass.states.get(entity)) if entity else None

    def _track_phase(self) -> None:
        """Follow the heating phases and learn from the finished ones."""
        tuning = self.conf[CONF_TUNING] != TUNING_MANUAL
        if not self.conf[CONF_LEARN] and not tuning:
            return
        room = self._reference("heat")
        if room is None:
            return
        # Only what the radiators do says something about their brake
        heating = self._active_role() == "heat" and not self._sensor_stale and self._heat_source() != HEAT_AIR_CONDITIONER
        # The heater with the lowest offset closes first, the room settles at its target
        offset = min((d.offset for d in self._devices if d.role == "heat"), default=0.0)
        target = self._profiles["heat"]["target"] + offset
        now = dt_util.utcnow().timestamp()
        if tuning:
            self._track_tuning(now, room, target, heating)
        if not self.conf[CONF_LEARN]:
            return
        phase = self._phase.update(now, room, target, heating, self._flow())
        if phase is None:
            return
        self.runtime.learner.learn(phase)
        self._save_learned()
        self.async_write_ha_state()

    def _track_tuning(self, now: float, room: float, target: float, heating: bool) -> None:
        """Measure the heating phases for the optimizer and tell what came of them."""
        optimizer = self.runtime.optimizer
        phase = optimizer.observer.update(now, room, target, heating)
        if phase is None:
            return
        automatic = self.conf[CONF_TUNING] == TUNING_AUTOMATIC
        result = optimizer.add(phase, automatic, now)
        self._save_learned()
        if result is not None:
            if automatic:
                self._tune_devices()
            kp, ki = self.conf[CONF_KP], self.conf[CONF_KI]
            message = say(self.hass, "tuning_step" if automatic else "tuning_proposal", reason=say(self.hass, f"tuning_{result['reason']}"), kp=round(kp * result["kp_factor"], 3), ki=round(ki * result["ki_factor"], 3))
            self.hass.async_create_task(self.async_log(message))
        self.async_write_ha_state()

    def _save_learned(self) -> None:
        self.runtime.store.async_delay_save(self.runtime.stored, STORE_DELAY_SEC)

    async def async_reset_learning(self) -> None:
        """Forget the learned factors and go back to the values the user set."""
        self.runtime.learner.reset()
        self.runtime.optimizer.reset()
        self.runtime.model.reset()
        self.runtime.feel.reset()
        self.runtime.airing.reset()
        self._planner.reset()
        self._tune_devices()
        self._save_learned()
        self.async_write_ha_state()

    # Commands from Home Assistant

    def _refuse_when_locked(self, role: str) -> None:
        """Nothing from outside, be it a dashboard, Alexa or an automation, touches a locked heating."""
        if role == "heat" and self.lock.enabled:
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="heat_locked", translation_placeholders={"room": self.room})

    # HA marks the service handlers final, but only they tell a call from outside from our own mode changes
    async def async_handle_set_hvac_mode_service(self, hvac_mode: HVACMode) -> None:  # type: ignore[misc]
        if hvac_mode == HVACMode.HEAT:
            self._refuse_when_locked("heat")
        await super().async_handle_set_hvac_mode_service(hvac_mode)

    async def async_handle_set_preset_mode_service(self, preset_mode: str) -> None:  # type: ignore[misc]
        self._refuse_when_locked(self.profile)
        await super().async_handle_set_preset_mode_service(preset_mode)

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        before = self.profile
        self._set_mode(HVACMode(hvac_mode))
        if self.profile != before:
            await self.routines.async_apply_sleep()
        if not await self.lock.check():
            await self._async_regulate(force=True)

    async def async_set_routine(self, routine: str, enabled: bool) -> None:
        """Switch one routine of this thermostat on or off."""
        await self.routines.async_set_enabled(routine, enabled)
        self.async_write_ha_state()

    async def async_turn_on(self) -> None:
        self._refuse_when_locked(self.profile)
        await self.async_set_hvac_mode(HVACMode(self.profile))

    async def async_set_temperature(self, **kwargs: Any) -> None:
        mode = kwargs.get(ATTR_HVAC_MODE)
        self._refuse_when_locked("heat" if mode == HVACMode.HEAT else "cool" if mode == HVACMode.COOL else self.profile)
        if (target := kwargs.get(ATTR_TEMPERATURE)) is not None and self._mode != HVACMode.OFF:
            m = self._moment()
            if self.wellbeing:
                # Up or down from a voice assistant or a plain thermostat card is a feeling, not a number
                await self.async_feel(feeling_for_step(float(target) - self.active_target), "device")
                return
            if self._profiles[self.profile]["preset"] != PRESET_NONE:
                # Away from a preset says a little about what feels right there. Without a preset there is
                # nothing fixed to measure against: every step counted from the value set before it, and
                # two steps down by hand left Thermal Wellbeing another step below what was asked for.
                self.runtime.feel.hand_set(float(target), m)
                self._save_learned()
        await self.async_apply_target(**kwargs)

    async def async_apply_target(self, **kwargs: Any) -> None:
        """Take over a setpoint, used by the service and the routines."""
        if (mode := kwargs.get(ATTR_HVAC_MODE)) is not None and mode in self.hvac_modes:
            self._set_mode(HVACMode(mode))
        if (target := kwargs.get(ATTR_TEMPERATURE)) is not None:
            self._profiles[self.profile] = {"target": float(target), "preset": PRESET_NONE, "base": float(target)}
            self.routines.preset_changed(PRESET_NONE)
        if not await self.lock.check():
            await self._async_regulate(force=True)

    async def async_set_preset_mode(self, preset_mode: str) -> None:
        profile = self._profiles[self.profile]
        profile["preset"] = preset_mode
        if preset_mode != PRESET_NONE:
            profile["target"] = profile["base"] = self.conf[f"{self.profile}_{preset_mode}"]
        self.routines.preset_changed(preset_mode)
        await self._async_regulate(force=True)

    async def async_cool_target(self, target: float, preset: str = PRESET_NONE) -> None:
        """Change the cooling setpoint only, whatever the mode. Used by the night cascade."""
        self._profiles["cool"] = {"target": float(target), "preset": preset, "base": float(target)}
        await self._async_regulate(force=True)

    async def async_force_off(self) -> None:
        """Switch off and send the command again, also when it looks like it was already sent."""
        self._set_mode(HVACMode.OFF)
        for device in self._devices:
            device.command = None
        await self._async_regulate(force=True)

    async def async_regulate_now(self) -> None:
        """Bring the devices in line right away."""
        await self._async_regulate(force=True)

    # Thermal Wellbeing

    def _base(self) -> float:
        """Return what the running preset stands for, the learned feeling sits on top."""
        profile = self._profiles[self.profile]
        if profile["preset"] != PRESET_NONE:
            preset_value: float = self.conf[f"{self.profile}_{profile['preset']}"]
            return preset_value
        return profile.get("base", profile["target"])

    def _moment(self) -> Moment:
        local = dt_util.now()
        preset = self._profiles[self.profile]["preset"]
        return Moment(local.timestamp(), local.hour + local.minute / 60, local.weekday() >= 5, self._outdoor(), f"{self.profile}_{preset}", self._base())

    def _apply_feel(self) -> None:
        """In Thermal Wellbeing the target is what feels right now."""
        if not self.wellbeing or self._mode == HVACMode.OFF:
            return
        self._profiles[self.profile]["target"] = self.runtime.feel.target(self._moment())

    @property
    def tendency(self) -> str:
        """Return whether the room is getting warmer, cooler or holds, the only thing shown instead of numbers."""
        active = self._mode != HVACMode.OFF and self._blocked_by() is None
        self._tendency = tendency(self._reference(self.profile), self.target_temperature, active, self._tendency)
        return self._tendency

    async def async_feel_service(self, feeling: str) -> None:
        """The feel action. From a dashboard (a person logged in) the follow-up question shows there."""
        context = self._context
        # Straight from a person, not through a script or an automation they started
        user = context.user_id if context is not None and context.parent_id is None else None
        await self.async_feel(feeling, "dashboard" if user else "device", user)

    async def async_feel(self, feeling: str, source: str = "device", user: str | None = None) -> None:
        """Take how it feels in the room. In the thermostat mode it moves the setpoint.

        source says where the answer came from, the follow-up question goes back there:
        dashboard (the card shows it to that user), push (a push to the phone that answered)
        or device (a knob or a voice assistant, which have no screen: a push).
        """
        self._refuse_when_locked(self.profile)
        m = self._moment()
        # With the window open a feeling says nothing about the room: kept, not learned
        special = "window" if self._window_open else "sensor" if self._sensor_stale else None
        target = self.runtime.feel.feel(feeling, self._reference(self.profile), self.active_target, m, special)
        if self.runtime.feel.checking is not None:
            self.runtime.feel.checking.update({"via": source, "user": user})
            if source != "dashboard":
                self.hass.async_create_task(self._async_ask_reason(answering=source == "push"))
        if not self.wellbeing:
            self._profiles[self.profile] = {"target": target, "preset": PRESET_NONE, "base": target}
            self.routines.preset_changed(PRESET_NONE)
        self._reached_since = None
        self._aired = None  # a new wish ends the gentle way back after airing
        self.runtime.airing.cancel()  # and the room is not left alone any more, its afterglow cannot be measured
        self._save_learned()
        await self._async_regulate(force=True)

    async def async_explain_feeling(self, reason: str, note: str | None = None) -> None:
        """Why the last answer was unusual. Anything but normal keeps it out of what is learned."""
        if reason == "other" and note:
            reason = f"other:{note.strip()[:60]}"
        if not self.runtime.feel.explain(reason, self._moment()):
            self._save_learned()  # "normal" may have ended a visit
            self.async_write_ha_state()
            return
        if reason == "mistake":
            self._apply_feel()  # back to where it was before the bump, the devices follow
            await self.async_log(say(self.hass, "feel_undone"))
        elif reason != "normal":
            await self.async_log(say(self.hass, "feel_reason", reason=self._reason_text(reason)))
        self._save_learned()
        await self._async_regulate(force=True)

    def _reason_text(self, reason: str) -> str:
        if reason.startswith("other:"):
            return reason[6:]
        return say(self.hass, f"why_{reason}")

    async def _async_ask_reason(self, answering: bool = False) -> None:
        await self.async_ask(
            say(self.hass, "feel_why_title", name=self.room),
            say(self.hass, "feel_why_body"),
            [*({"action": f"{REASON_ACTION}{r}_{self._entry.entry_id}", "title": say(self.hass, f"why_btn_{r}")} for r in ("mistake", "guests", "sport", "unwell", "arrived", "normal")),
             {"action": f"{REASON_ACTION}other_{self._entry.entry_id}", "title": say(self.hass, "why_btn_other"), "behavior": "textInput", "textInputButtonTitle": say(self.hass, "why_send")}],
            answering=answering,
        )

    async def async_set_wellbeing(self, enabled: bool) -> None:
        """Switch between Thermal Wellbeing and the thermostat. The room does not jump either way."""
        if enabled == self.wellbeing:
            return
        profile = self._profiles[self.profile]
        if enabled and profile["preset"] == PRESET_NONE:
            profile["base"] = profile["target"]
        if not enabled:
            # The setpoint starts where Thermal Wellbeing held the room
            self._profiles[self.profile] = {"target": profile["target"], "preset": PRESET_NONE, "base": profile["target"]}
            self.routines.preset_changed(PRESET_NONE)
        self.wellbeing = enabled
        await self._async_regulate(force=True)

    def _feel_done(self) -> bool:
        """The room got there, or the devices already do all they can: a radiator that is shut cannot cool."""
        tendency = self.tendency
        if tendency == "holding":
            return True
        action = self.hvac_action
        return (tendency == "cooling" and action != HVACAction.COOLING) or (tendency == "warming" and action != HVACAction.HEATING)

    async def _async_ask_feeling(self) -> None:
        """Ask how it feels once the room got where the last answer sent it."""
        feel = self.runtime.feel
        if feel.arrived(dt_util.utcnow().timestamp(), self._feel_done()):
            self._save_learned()
            self.async_write_ha_state()
        if not self.wellbeing or self._mode == HVACMode.OFF or feel.ask_at is None:
            self._reached_since = None
            return
        now = dt_util.utcnow().timestamp()
        if self.tendency == "holding":
            self._reached_since = self._reached_since or now
        else:
            self._reached_since = None
        if not feel.due(now, self._reached_since) or self._window_open:
            return  # with the window open the answer would say nothing about the room, ask once it is closed
        feel.asked()
        self._save_learned()
        self.hass.bus.async_fire(f"{DOMAIN}_ask", {"entity_id": self.entity_id, "room": self.room})
        await self.async_ask(say(self.hass, "feel_ask_title", name=self.room), say(self.hass, "feel_ask_body"))

    async def _on_push_answer(self, event: Event) -> None:
        """A button of the question was tapped."""
        action = str(event.data.get("action", ""))
        if not action.startswith(ASK_ACTION) or not action.endswith(f"_{self._entry.entry_id}"):
            return
        feeling = action[len(ASK_ACTION):-len(self._entry.entry_id) - 1]
        if feeling in FEELINGS:
            await self.async_feel(feeling, "push")

    async def _on_push_reason(self, event: Event) -> None:
        """A button of the follow-up question was tapped, or something was written."""
        action = str(event.data.get("action", ""))
        if not action.startswith(REASON_ACTION) or not action.endswith(f"_{self._entry.entry_id}"):
            return
        reason = action[len(REASON_ACTION):-len(self._entry.entry_id) - 1]
        if reason in (*REASONS, "normal"):
            await self.async_explain_feeling(reason, event.data.get("reply_text"))

    async def async_ask(self, title: str, message: str, actions: list[dict[str, Any]] | None = None, answering: bool = False) -> None:
        """Push the question with one button per feeling, only to someone at home without a focus mode.

        A follow-up to an answer just given on the phone always goes out: whoever answered is awake.
        """
        presence = self.conf.get(CONF_PRESENCE)
        quiet = self.conf.get(CONF_QUIET)
        if not answering and presence and not self.hass.states.is_state(presence, "home"):
            return
        if not answering and quiet and self.hass.states.is_state(quiet, STATE_ON):
            return
        actions = actions or [{"action": f"{ASK_ACTION}{feeling}_{self._entry.entry_id}", "title": say(self.hass, f"feel_{feeling}")} for feeling in FEELINGS]
        await self.async_notify(title, message, extra={"actions": actions})

    # Messages

    async def async_log(self, message: str, name: str | None = None) -> None:
        if self.hass.services.has_service("logbook", "log"):
            await self.hass.services.async_call("logbook", "log", {"name": name or self.room, "message": message}, blocking=False)

    async def async_notify(self, title: str, message: str, level: str | None = None, extra: dict[str, Any] | None = None) -> None:
        """Send a push. The critical level gets through silent modes."""
        service = self.conf.get(CONF_NOTIFY)
        if not service or "." not in service:
            return
        data: dict[str, Any] = {"title": title, "message": message}
        if level == "critical":
            data["data"] = {"push": {"interruption-level": "critical", "sound": {"name": "default", "critical": 1, "volume": 1.0}}}
        elif level:
            data["data"] = {"push": {"interruption-level": level}}
        if extra:
            data["data"] = {**data.get("data", {}), **extra}
        domain, name = service.split(".", 1)
        try:
            await self.hass.services.async_call(domain, name, data, blocking=False)
        except HomeAssistantError as err:
            _LOGGER.warning("%s: push failed: %s", self.entity_id, err)

    async def async_speak(self, message: str) -> None:
        """Say it out loud when somebody is home and no focus mode is on."""
        service = self.conf.get(CONF_TTS)
        if not service or "." not in service:
            return
        presence = self.conf.get(CONF_PRESENCE)
        quiet = self.conf.get(CONF_QUIET)
        if presence and not self.hass.states.is_state(presence, "home"):
            return
        if quiet and self.hass.states.is_state(quiet, STATE_ON):
            return
        domain, name = service.split(".", 1)
        data = {"message": message, "target": self.conf.get(CONF_TTS_TARGETS, []), "data": {"type": "tts"}}
        try:
            await self.hass.services.async_call(domain, name, data, blocking=False)
        except HomeAssistantError as err:
            _LOGGER.warning("%s: announcement failed: %s", self.entity_id, err)

    # Regulation

    def device_name(self, device: Device) -> str:
        state = self.hass.states.get(device.entity_id)
        return state.name if state else device.entity_id

    def device_state(self, device: Device) -> State | None:
        return self._device_state(device)

    def _device_state(self, device: Device) -> State | None:
        state = self.hass.states.get(device.entity_id)
        return None if state is None or state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN) else state

    async def _async_regulate(self, force: bool = False) -> None:
        """Bring all devices in line. A dead device never holds back the others."""
        async with self._lock:
            now = dt_util.utcnow()
            await self._async_step("outdoor temperature", lambda: self._update_outdoor(now))
            await self._async_step("thermal wellbeing", self._apply_feel)
            await self._async_step("room sensor", lambda: self._watch_sensor(now))
            factor = 1.0
            if self.conf[CONF_LEARN]:
                try:
                    factor = self.runtime.learner.factor(self._flow())
                except Exception:
                    _LOGGER.debug("%s: the learned brake cannot be read", self.entity_id, exc_info=True)
            for device in self._devices:
                await self._async_step(f"regulation of {device.entity_id}", partial(self._async_regulate_device, device, now, force, factor))
            # The room temperature first, so the device judges on the room and not on its radiator
            await self._async_step("room temperature for the devices", lambda: self._async_feed_room_temperature(now))
            await self._async_step("valve control", lambda: self._async_valve_control(now, force))
            await self._async_step("child locks", self._async_child_locks)
        self.async_write_ha_state()

    async def _async_regulate_device(self, device: Device, now: datetime, force: bool, factor: float) -> None:
        state = self._device_state(device)
        if state is None:
            device.command = None  # send again as soon as it is back
            if not device.judged:
                # Just started and the device has not reported yet, while its valve opening may already be
                # there: left as it is, like a room sensor that is awaited. Handed to the device instead, the
                # valve ran to its largest opening and back at nearly every start.
                device.kept = (now - self._started).total_seconds() <= SENSOR_GAP_SEC
            return
        device.judged = True
        if device.role == "heat":
            device.regulator.kd = device.kd * factor
        self._resend_lost(device, state, now)
        wanted = self._wanted(device, state, now, force)
        if wanted == KEEP:
            return
        await self._async_send(device, state, wanted)
        await self._async_fan(device, state, wanted)

    # Child lock

    def _sibling(self, device: Device, domain: str, suffix: str) -> str | None:
        """Return an entity of the device a thermostat belongs to."""
        registry = er.async_get(self.hass)
        entry = registry.async_get(device.entity_id)
        if entry is None or entry.device_id is None:
            return None
        for other in er.async_entries_for_device(registry, entry.device_id):
            if other.domain == domain and other.entity_id.endswith(suffix):
                return other.entity_id
        return None

    def _child_lock_of(self, device: Device) -> str | None:
        return self._sibling(device, "switch", CHILD_LOCK_SUFFIX)

    # Safety net

    def _find_safety_net(self) -> None:
        """A valve under valve control that takes an outside temperature gets the room temperature as well.

        Should Home Assistant stop, the valve stays where it was. With the room temperature
        and a setpoint a little above the target the device closes on its own once the room
        gets too warm, and after two hours without news it goes on with its own sensor.
        """
        for device in self._devices:
            if device.opening:
                device.external = self._sibling(device, "number", EXTERNAL_SUFFIX)
                device.sensor_select = self._sibling(device, "select", SENSOR_SELECT_SUFFIX) if device.external else None

    async def _async_feed_room_temperature(self, now: datetime) -> None:
        """Send the room temperature on a change and as a sign of life, never more often than that, for the battery."""
        if self._sensor_stale:
            await self._async_use_own_temperature()
            return
        room = self.real_temperature()
        if room is None:
            return  # a short gap: the device keeps the last value
        room = round(room, 1)
        for device in self._devices:
            if not device.external or self._device_state(device) is None:
                continue
            due = device.external_sent_at is None or (now - device.external_sent_at).total_seconds() >= EXTERNAL_ALIVE_SEC
            if due or device.external_sent is None or abs(room - device.external_sent) >= EXTERNAL_CHANGE:
                try:
                    await self._async_number(device.external, room)
                    device.external_sent, device.external_sent_at = room, now
                except (HomeAssistantError, TimeoutError) as err:
                    _LOGGER.warning("%s: room temperature to %s failed: %s", self.entity_id, device.external, err)
                    continue
            await self._async_use_room_temperature(device)

    async def _async_use_room_temperature(self, device: Device) -> None:
        """Have the device judge on the room temperature, only a state read unless it still uses its own sensor."""
        select = self.hass.states.get(device.sensor_select) if device.sensor_select else None
        if select is None or select.state != EXTERNAL_LOCAL or device.external_sent is None:
            return
        try:
            async with asyncio.timeout(COMMAND_TIMEOUT_SEC):
                await self.hass.services.async_call("select", "select_option", {ATTR_ENTITY_ID: device.sensor_select, "option": EXTERNAL_REMOTE}, blocking=True)
        except (HomeAssistantError, TimeoutError) as err:
            _LOGGER.warning("%s: temperature source of %s failed: %s", self.entity_id, device.entity_id, err)

    async def _async_use_own_temperature(self) -> None:
        """The room sensor is gone: the devices judge on their own sensor at once.

        By itself a device only does that after two hours without news. Until then it compared its
        setpoint with the last room temperature it got, a value that no longer moves: a room that was
        below the target then was heated for two hours without anything looking at the temperature.
        """
        for device in self._devices:
            if not device.sensor_select or self._device_state(device) is None:
                continue
            device.external_sent = device.external_sent_at = None  # once the sensor is back it gets the room first
            select = self.hass.states.get(device.sensor_select)
            if select is None or select.state != EXTERNAL_REMOTE:
                continue
            try:
                async with asyncio.timeout(COMMAND_TIMEOUT_SEC):
                    await self.hass.services.async_call("select", "select_option", {ATTR_ENTITY_ID: device.sensor_select, "option": EXTERNAL_LOCAL}, blocking=True)
            except (HomeAssistantError, TimeoutError) as err:
                _LOGGER.warning("%s: temperature source of %s failed: %s", self.entity_id, device.entity_id, err)

    async def _async_child_locks(self) -> None:
        """In the thermostat mode and under a heating lock the knob is locked, in Thermal Wellbeing it is an answer."""
        wanted = "off" if self.wellbeing and not self.lock.enabled else "on"
        for device in self._devices:
            if device.role != "heat" or (entity := self._child_lock_of(device)) is None:
                continue
            state = self.hass.states.get(entity)
            if state is None or state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN, wanted):
                continue
            try:
                async with asyncio.timeout(COMMAND_TIMEOUT_SEC):
                    await self.hass.services.async_call("switch", f"turn_{wanted}", {ATTR_ENTITY_ID: entity}, blocking=True)
            except (HomeAssistantError, TimeoutError) as err:
                _LOGGER.warning("%s: child lock %s failed: %s", self.entity_id, entity, err)

    # Valve control

    @property
    def _valve_devices(self) -> list[Device]:
        return [d for d in self._devices if d.opening]

    def _outdoor(self) -> float | None:
        entity = self.conf.get(CONF_OUTDOOR)
        return _as_float(self.hass.states.get(entity)) if entity else None

    async def _async_valve_control(self, now: datetime, force: bool) -> None:
        """Plan the opening of the room and hand it to every valve under valve control."""
        devices = self._valve_devices
        if not devices:
            return
        planner = self._planner
        regulated = [d for d in devices if d.regulated]
        # The same value the devices were judged on, also across a short gap of the sensor
        room = self._fresh_reference("heat", now) if regulated else None
        if regulated and not any(self._valve_reachable(d) for d in regulated):
            # Nothing reaches the radiators: planning on would only pile up the correction and the
            # PI sum, and take a valve that never moved for a radiator that gives no heat
            planner.reset()
        elif regulated and room is not None:
            kept = planner.learned()
            largest = float(self.conf.get(CONF_VALVE_MAX) or 100.0)
            wanted = planner.plan(now.timestamp(), room, self._control_target(now), self._outdoor_or_default(), self._flow(), largest)
            if planner.mode == "pi" and not planner.warming:
                # A strong radiator: the simple regulator works within the smaller range. The warm-up already
                # asks for the largest opening: scaled once more, 30 % became 9 % and the room stayed cold.
                wanted *= largest / 100.0
            planner.command(now.timestamp(), min(wanted, largest))
            planner.watch(now.timestamp(), room, self._control_target(now), largest)
            if planner.learned() != kept:
                self._save_learned()  # what the room needs must survive a restart, also while the model rests
        else:
            planner.reset()
            # What the valves got instead counts as the last move
            fixed = {d.valve for d in devices if not d.regulated}
            planner.last_valve = fixed.pop() if len(fixed) == 1 else None
        for device in devices:
            if not device.kept:
                await self._async_valve(device, planner.last_valve if device.regulated else device.valve, force)

    def _valve_reachable(self, device: Device) -> bool:
        """Return whether the device and its valve opening answer, so a command can reach the valve."""
        opening = self.hass.states.get(device.opening) if device.opening else None
        return self._device_state(device) is not None and opening is not None and opening.state not in (STATE_UNAVAILABLE, STATE_UNKNOWN)

    def _outdoor_or_default(self) -> float:
        outdoor = self._outdoor()
        return 10.0 if outdoor is None else outdoor

    async def _async_valve(self, device: Device, opening: float | None, force: bool) -> None:
        """Set the valve to an opening, or hand it back to the device with None.

        The TRV moves to the opening degree while it wants heat and to 100 minus the
        closing degree while it does not, so with both set the valve stays where we want it.
        """
        if opening is None:
            # The device decides, but a radiator too strong for its room stays within its largest opening.
            # Wide open it overheated the room whenever the room sensor was gone.
            values = (float(self.conf.get(CONF_VALVE_MAX) or 100.0), 100.0)
        elif device.external:
            values = (opening, 100.0)  # safety net: closed whenever the device itself finds the room warm enough
        else:
            values = (opening, 100.0 - opening)
        for entity, value in zip((device.opening, device.closing), values):
            state = self.hass.states.get(entity) if entity is not None else None
            if entity is None or state is None or state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
                continue  # asleep or gone, the next cycle tries again
            current = _as_float(state)
            if not force and current is not None and abs(current - value) < 0.5:
                continue
            try:
                await self._async_number(entity, value)
            except (HomeAssistantError, TimeoutError) as err:
                _LOGGER.warning("%s: valve command to %s failed: %s", self.entity_id, entity, err)

    async def _async_number(self, entity: str, value: float) -> None:
        async with asyncio.timeout(COMMAND_TIMEOUT_SEC):
            await self.hass.services.async_call("number", "set_value", {ATTR_ENTITY_ID: entity, "value": value}, blocking=True)

    def _track_valves(self) -> None:
        """Let the room model learn from what the valves did."""
        devices = self._valve_devices
        if not devices:
            return
        model = self.runtime.model
        room = self.real_temperature()
        outdoor = self._outdoor()
        # What the valve reports, not what was sent: a radio that lost its commands for hours made the model
        # learn that a wide open valve does not heat (sent 80 %, the valve stayed at 5 % for three hours)
        openings = [_as_float(self.hass.states.get(d.opening) if d.opening else None) if d.regulated else d.valve for d in devices]
        known = [o for o in openings if o is not None]
        if room is None or outdoor is None or self._sensor_stale or self._window_open or len(known) < len(openings):
            model.interrupt()  # nobody knows what the valves did, or the window spoils the balance
            return
        largest = float(self.conf.get(CONF_VALVE_MAX) or 100.0)
        if model.observe(dt_util.utcnow().timestamp(), room, outdoor, sum(known) / len(known), self._flow(), largest):
            self._save_learned()

    def valve_status(self) -> dict[str, Any] | None:
        """What the valve control does and knows, None without its valves."""
        devices = self._valve_devices
        if not devices:
            return None
        openings = [self._planner.last_valve if d.regulated else d.valve for d in devices]
        return {
            "valve": openings[0] if len(set(openings)) == 1 else None,
            "control": self._planner.mode if any(d.regulated for d in devices) else "device" if None in openings else "closed",
            "warming": self._planner.warming,
            "trim": round(self._planner.trim, 1),
            "forecast": self._planner.forecast,
            "bias": round(self.runtime.model.bias, 3),
            **self.runtime.model.summary(self.active_target, self._flow()),
        }

    def _wanted(self, device: Device, state: State, now: datetime, force: bool) -> float | str:
        """Return what the device should do: OFF, a pass-through mode or a setpoint."""
        was_shut, device.shut = device.shut, False  # only the regulation below keeps it
        device.valve, device.regulated, device.kept = None, False, False  # the device decides unless said otherwise below
        if self.lock.frost_active and device.role == "heat":
            return self._fit(self.conf[CONF_LOCK_FROST_OFF], state)
        target = (self._control_target(now) if device.role == "heat" else self.active_target) + device.offset
        if not self._acts(device) or self._blocked_by() == "outdoor":
            device.last_run = None
            device.valve = 0.0
            return OFF
        if self._window_open:
            device.last_run = None
            device.valve = 0.0
            return OFF if device.role == "cool" else self.conf["heat_frost"]
        if self._mode in PASS_THROUGH:
            device.last_run = None
            return self._mode.value
        role = self._mode_role()
        assert role is not None  # off was answered above: no device acts then
        room = self._fresh_reference(role, now)
        if room is None and self._sensor_awaited:  # just started, the sensor will report in a moment
            device.kept = True
            return KEEP
        if room is None:  # sensor gone: the device regulates on its own sensor
            return self._fit(target, state)
        if device.opening:
            # Valve control: the device keeps the target as a fallback, the valve follows the room plan.
            # With the safety net the device only steps in when the room is clearly too warm.
            device.last_run = None
            device.regulated = True
            return self._fit(target + (SAFETY_MARGIN if device.external else 0.0), state)

        periods = 1.0
        if device.last_run is not None:
            periods = (now - device.last_run).total_seconds() / 60 / self.conf[CONF_PERIOD]
        device.last_run = now
        direction = 1 if role == "heat" else -1
        if device.role == "heat":
            if device.last_target is not None and target < device.last_target:
                # What was saved up for the higher target would only overshoot the new one
                device.regulator.integral = min(device.regulator.integral, 0.0)
            device.last_target = target
        before = device.regulator.integral
        value = device.regulator.update(target, room, periods, now.timestamp(), direction)
        if device.role == "heat" and self._past_target(was_shut, room):
            device.shut = True
            # The radiator is closed already, a growing negative sum would only delay the next heating.
            # A positive sum may still shrink, a negative one stays where it was.
            device.regulator.integral = max(device.regulator.integral, min(before, 0.0))
            return self._fit(state.attributes.get("min_temp", self.min_temp), state)
        if self.conf[CONF_DEVICE_TEMP] and (own := state.attributes.get("current_temperature")) is not None:
            value += own - room  # the device sits elsewhere, tell it in its own scale
        wanted = self._fit(value, state)
        if not force and isinstance(device.command, float) and abs(wanted - device.command) < self.conf[CONF_DTEMP]:
            return device.command  # spare the radio
        return wanted

    def _past_target(self, was_shut: bool, room: float) -> bool:
        """Radiators are slow to close, so a room clearly too warm gets a clear command.

        Measured against the target of the room: an offset only shifts what a single radiator is told.
        """
        over = round(room - self.active_target, 2)
        return over > CLOSE_RELEASE if was_shut else over >= CLOSE_ABOVE

    def _fit(self, value: float, state: State) -> float:
        """Round to the regulation step and stay within the limits of the device."""
        step = self.conf[CONF_DTEMP] or 0.5
        value = round(value / step) * step
        low = state.attributes.get("min_temp", self.min_temp)
        high = state.attributes.get("max_temp", self.max_temp)
        return float(min(high, max(low, value)))

    async def _async_send(self, device: Device, state: State, wanted: float | str) -> None:
        """Send only what changed. A failed command is repeated in the next cycle."""
        modes = state.attributes.get("hvac_modes") or []
        try:
            if wanted == OFF:
                if HVACMode.OFF in modes:
                    # Also when it was started behind our back: that is the interlock
                    if state.state != HVACMode.OFF:
                        await self._async_command(SERVICE_SET_HVAC_MODE, device, {ATTR_HVAC_MODE: HVACMode.OFF})
                elif device.command != OFF:
                    # Some valves have no off mode, their lowest setpoint means off
                    await self._async_command(SERVICE_SET_TEMPERATURE, device, {ATTR_TEMPERATURE: state.attributes.get("min_temp", self.min_temp)})
                device.command = OFF
                return
            if isinstance(wanted, str):  # drying or fan only, the device decides the rest
                if state.state != wanted:
                    await self._async_command(SERVICE_SET_HVAC_MODE, device, {ATTR_HVAC_MODE: wanted})
                device.command = wanted
                return
            mode = self._mode_role() or device.role
            if state.state != mode and mode in modes:
                await self._async_command(SERVICE_SET_HVAC_MODE, device, {ATTR_HVAC_MODE: mode})
                device.command = None
            if device.command != wanted:
                await self._async_command(SERVICE_SET_TEMPERATURE, device, {ATTR_TEMPERATURE: wanted})
                device.command = wanted
        except (HomeAssistantError, TimeoutError) as err:
            device.command = None
            _LOGGER.warning("%s: command to %s failed: %s", self.entity_id, device.entity_id, err)

    async def _async_command(self, service: str, device: Device, data: dict[str, Any]) -> None:
        device.sent_at = dt_util.utcnow()
        device.answered = False
        await self._async_call(service, device, data)

    async def _async_fan(self, device: Device, state: State, wanted: float | str) -> None:
        """Turn the fan of the air conditioner up while it has a lot to do."""
        if not self.conf[CONF_FAN_BOOST] or device.role != "cool":
            return
        fan = state.attributes.get("fan_mode")
        fans = state.attributes.get("fan_modes") or []
        room = self._reference("cool")
        boost = isinstance(wanted, float) and self._mode == HVACMode.COOL and room is not None and wanted - room <= -FAN_BOOST_GAP
        try:
            if boost and fan != "high" and "high" in fans:
                await self._async_call(SERVICE_SET_FAN_MODE, device, {ATTR_FAN_MODE: "high"})
            elif not boost and fan not in FAN_QUIET_MODES and "auto" in fans and wanted != OFF:
                await self._async_call(SERVICE_SET_FAN_MODE, device, {ATTR_FAN_MODE: "auto"})
        except (HomeAssistantError, TimeoutError) as err:
            _LOGGER.warning("%s: fan command to %s failed: %s", self.entity_id, device.entity_id, err)

    async def _async_call(self, service: str, device: Device, data: dict[str, Any]) -> None:
        async with asyncio.timeout(COMMAND_TIMEOUT_SEC):
            await self.hass.services.async_call(CLIMATE_DOMAIN, service, {ATTR_ENTITY_ID: device.entity_id, **data}, blocking=True)
