"""The humidity values of the room and what the regulation is doing, as sensors with history."""

from datetime import datetime
from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.const import PERCENTAGE, STATE_UNAVAILABLE, EntityCategory, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import dt as dt_util

from . import ThermGenieConfigEntry
from .const import CONF_HUMIDITY, CONF_SENSOR, CONF_VALVE_CONTROL, CONF_LEARN, CONF_SLEEP, CONF_TUNING, CONF_WAKE, DEFAULTS, TUNING_MANUAL
from .climate import Device
from .entity import ThermostatEntity
from .optimizer import PHASES_PER_STEP
from .settings import heating


# Push only: nothing is polled, and the actions decide for themselves when a device is written.
PARALLEL_UPDATES = 0


async def async_setup_entry(hass: HomeAssistant, entry: ThermGenieConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    conf = {**entry.data, **entry.options}
    climate = entry.runtime_data.climate
    assert climate is not None  # the thermostat is set up before its helpers
    entities: list[SensorEntity] = [BlockedSensor(entry, "blocked_by")]
    entities += [DeviceCommandSensor(entry, device) for device in climate.devices]
    entities += [TendencySensor(entry, "tendency"), FeelingSensor(entry, "feeling")]
    if conf.get(CONF_HUMIDITY):
        entities += [ComfortValueSensor(entry, key) for key in ("humidex", "dew_point", "comfort_temperature")]
    if conf.get(CONF_WAKE) or conf.get(CONF_SLEEP):
        entities.append(NextWakeSensor(entry, "wake_at"))
    if conf.get(CONF_LEARN):
        entities += [OvershootSensor(entry, "overshoot"), BrakeFactorSensor(entry, "brake_factor")]
    if heating({**DEFAULTS, **conf}):
        entities += [TuningSensor(entry, "tuning_state"), TunedGainSensor(entry, "tuned_kp"), TunedGainSensor(entry, "tuned_ki")]
    if conf.get(CONF_VALVE_CONTROL):
        entities.append(ValveOpeningSensor(entry, "valve_opening"))
    entry.runtime_data.add(async_add_entities, entities)


class ComfortValueSensor(ThermostatEntity, SensorEntity):
    """Humidex, dew point or comfort temperature of the room."""

    _attr_device_class = SensorDeviceClass.TEMPERATURE
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_state_class = SensorStateClass.MEASUREMENT

    @property
    def available(self) -> bool:
        """Calculated from two sensors: while one of them is gone there is nothing to calculate.

        The thermostat itself stays available without its sensor, it still has to close for an open
        window, hold a lock and guard against frost.
        """
        conf = self.climate.conf
        states = [self.hass.states.get(conf[key]) for key in (CONF_SENSOR, CONF_HUMIDITY)]
        return all(state is not None and state.state != STATE_UNAVAILABLE for state in states)

    @property
    def native_value(self) -> float | None:
        return self.climate.comfort_values()[self._key]


class BlockedSensor(ThermostatEntity, SensorEntity):
    """Why the thermostat holds back although its mode says otherwise."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_options = ["none", "window", "outdoor"]

    @property
    def native_value(self) -> str:
        return self.climate.blocked_by or "none"


class DeviceCommandSensor(ThermostatEntity, SensorEntity):
    """The shifted setpoint a device got last, nothing while it is off."""

    _attr_device_class = SensorDeviceClass.TEMPERATURE
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, entry: ThermGenieConfigEntry, device: Device) -> None:
        super().__init__(entry, "device_command", f"device_command_{device.entity_id}")
        state = self.climate.hass.states.get(device.entity_id)
        self._attr_translation_placeholders = {"device": state.name if state else device.entity_id}
        self._device = device

    @property
    def native_value(self) -> float | None:
        return self._device.command if isinstance(self._device.command, float) else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        regulator = self._device.regulator
        return {"offset": self._device.offset, "brake": round(regulator.d_offset, 2), "integral": round(regulator.integral, 2)}


class NextWakeSensor(ThermostatEntity, SensorEntity):
    """When the next heating up before the alarm starts."""

    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def native_value(self) -> datetime | None:
        moment = self.climate.routines.status(dt_util.utcnow()).get("wake_at")
        return dt_util.parse_datetime(moment) if moment else None


class _Learned(ThermostatEntity, SensorEntity):
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def _last(self) -> dict[str, Any] | None:
        history = self._runtime.learner.history
        return history[-1] if history else None


class OvershootSensor(_Learned):
    """Overshoot of the last finished heating phase."""

    _attr_device_class = SensorDeviceClass.TEMPERATURE_DELTA
    _attr_native_unit_of_measurement = UnitOfTemperature.KELVIN
    _attr_state_class = SensorStateClass.MEASUREMENT

    @property
    def native_value(self) -> float | None:
        return self._last.get("overshoot") if self._last else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {**(self._last or {}), "phases": len(self._runtime.learner.history)}


class BrakeFactorSensor(_Learned):
    """Learned factor on the D gain, the state is the factor of the last phase."""

    _attr_state_class = SensorStateClass.MEASUREMENT

    @property
    def native_value(self) -> float:
        return self._last.get("factor", 1.0) if self._last else 1.0

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return dict(self._runtime.learner.factors)


class TuningSensor(ThermostatEntity, SensorEntity):
    """What the optimizer is doing, with its measurements as attributes."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_options = ["off", "collecting", "proposal"]

    @property
    def native_value(self) -> str:
        if self.climate.conf[CONF_TUNING] == TUNING_MANUAL:
            return "off"
        return "proposal" if self._runtime.optimizer.proposal else "collecting"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        optimizer = self._runtime.optimizer
        return {
            "phases": len(optimizer.phases),
            "phases_needed": PHASES_PER_STEP,
            "kp_factor": optimizer.kp_factor,
            "ki_factor": optimizer.ki_factor,
            "measured": optimizer.measured,
            "proposal": optimizer.proposal,
            "last_phase": optimizer.history[-1] if optimizer.history else None,
            "steps": optimizer.steps[-5:],
        }


class TunedGainSensor(ThermostatEntity, SensorEntity):
    """The value of kp or ki the heating runs on right now."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_state_class = SensorStateClass.MEASUREMENT

    @property
    def native_value(self) -> float:
        return self.climate.tuned_gains[0 if self.translation_key == "tuned_kp" else 1]


class ValveOpeningSensor(ThermostatEntity, SensorEntity):
    """The valve opening the valve control chose, with what it learned about the room."""

    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_state_class = SensorStateClass.MEASUREMENT
    _unrecorded_attributes = frozenset({"curve"})

    @property
    def native_value(self) -> float | None:
        status = self.climate.valve_status()
        return status["valve"] if status else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return self.climate.valve_status() or {}


class TendencySensor(ThermostatEntity, SensorEntity):
    """Whether the room gets warmer, cooler or holds: what Thermal Wellbeing shows instead of numbers."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = ["warming", "holding", "cooling"]

    @property
    def native_value(self) -> str:
        return self.climate.tendency


class FeelingSensor(ThermostatEntity, SensorEntity):
    """The last feeling that was told."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = ["cold", "cool", "good", "warm", "hot"]

    @property
    def native_value(self) -> str | None:
        return self.climate.runtime.feel.last_feeling

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        feel = self.climate.runtime.feel
        return {"answers": sum(1 for a in feel.answers if a.weight == 1.0), "asking": feel.ask_at is not None}
