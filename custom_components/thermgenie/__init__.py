"""ThermGenie: one thermostat per room, regulated on the sensor that counts."""

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
import logging
from pathlib import Path
from typing import TYPE_CHECKING, Any

from homeassistant.components.frontend import add_extra_js_url
from homeassistant.components.http import StaticPathConfig
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv, entity_registry as er
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.storage import Store
from homeassistant.helpers.typing import ConfigType
from homeassistant.loader import async_get_integration

from .airing import AiringLearner
from .const import CONF_HEATERS, CONF_LOCK_VALVE, CONF_VALVES, DOMAIN
from .feel import FeelLearner
from .learning import Learner
from .optimizer import Optimizer
from .services import async_setup_services
from .valve_control import RoomModel

if TYPE_CHECKING:
    from .climate import ThermGenieClimate

_LOGGER = logging.getLogger(__name__)

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)
CARD_FILE = Path(__file__).parent / "frontend" / "thermgenie-card.js"
CARD_URL = "/thermgenie/thermgenie-card.js"


@dataclass
class Runtime:
    """What the platforms of one thermostat share."""

    store: Store[dict[str, Any]]
    learner: Learner
    device: DeviceInfo
    optimizer: Optimizer
    listeners: list[Callable[[], None]] = field(default_factory=list)
    climate: "ThermGenieClimate | None" = None
    live_changes: int = 0  # updates of the settings the running thermostat has taken over itself, still to be announced
    unique_ids: set[str] = field(default_factory=set)
    model: RoomModel = field(default_factory=RoomModel)  # what the valve control learned about the room
    feel: FeelLearner = field(default_factory=FeelLearner)  # what feels right, for Thermal Wellbeing
    airing: AiringLearner = field(default_factory=AiringLearner)  # how fast to warm up after airing

    def stored(self) -> dict[str, Any]:
        """Return what is kept across restarts."""
        return {**self.learner.as_dict(), "optimizer": self.optimizer.as_dict(), "valve_model": self.model.as_dict(), "feel": self.feel.as_dict(), "airing": self.airing.as_dict()}

    def updated(self) -> None:
        """Tell the helper entities that something changed."""
        for listener in self.listeners:
            listener()

    def add(self, async_add_entities: AddEntitiesCallback, entities: Iterable[Entity]) -> None:
        """Add entities and remember them, what is not added any more leaves the registry."""
        entities = list(entities)
        self.unique_ids.update(entity.unique_id for entity in entities if entity.unique_id is not None)
        async_add_entities(entities)

    async def async_change(self, hass: HomeAssistant, entry: "ThermGenieConfigEntry", changes: dict[str, Any], reload: bool = False) -> None:
        """Save settings. The regulators keep what they know unless the change needs a new setup."""
        options = {**entry.options, **changes}
        # Every update that changes the entry is announced once. Counted, not compared: the options were
        # compared before, and an update that left them alone (other devices in the data) was taken for
        # one already applied, the thermostat went on with the old devices.
        # While the thermostat is still being set up the entry announces nothing yet. Counted then, the
        # update stayed "still to be announced" for good and the next change that needs a new setup
        # was taken for it.
        if reload or _async_reload not in entry.update_listeners:
            hass.config_entries.async_update_entry(entry, options=options)
            if not reload and self.climate is not None:
                await self.climate.async_settings_changed()
            return
        self.live_changes += 1  # before the update: the entry may announce it while it is still being saved
        announced = False
        try:
            announced = hass.config_entries.async_update_entry(entry, options=options)
        finally:
            if not announced:
                self.live_changes -= 1  # nothing changed, so nothing is announced
        if self.climate is not None:
            await self.climate.async_settings_changed()


type ThermGenieConfigEntry = ConfigEntry[Runtime]


# They all follow the thermostat, so it comes first
HELPERS = [Platform.BINARY_SENSOR, Platform.BUTTON, Platform.NUMBER, Platform.SELECT, Platform.SENSOR, Platform.SWITCH, Platform.TIME]


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the actions and serve the card and its popup to every dashboard."""
    async_setup_services(hass)
    if "frontend" in hass.config.components:
        integration = await async_get_integration(hass, DOMAIN)
        await hass.http.async_register_static_paths([StaticPathConfig(CARD_URL, str(CARD_FILE), False)])
        add_extra_js_url(hass, f"{CARD_URL}?v={integration.version}")
    return True


async def async_migrate_entry(hass: HomeAssistant, entry: ThermGenieConfigEntry) -> bool:
    """Version 2 has no season any more, version 3 knows a valve per radiator instead of one for the lock."""
    if entry.version > 3:
        return False
    if entry.version == 1:
        gone = ("season_entity", "winter_state", "summer_state", "season_auto_on")
        registry = er.async_get(hass)
        if select := registry.async_get_entity_id("select", DOMAIN, f"{entry.entry_id}_season"):
            registry.async_remove(select)
        hass.config_entries.async_update_entry(
            entry,
            data={k: v for k, v in entry.data.items() if k not in gone},
            options={k: v for k, v in entry.options.items() if k not in gone},
            version=2,
        )
    if entry.version == 2:
        conf = {**entry.data, **entry.options}
        options = {k: v for k, v in entry.options.items() if k != CONF_LOCK_VALVE}
        if (valve := conf.get(CONF_LOCK_VALVE)) and (heaters := conf.get(CONF_HEATERS)):
            options[CONF_VALVES] = {heaters[0]: valve}
        hass.config_entries.async_update_entry(entry, data={k: v for k, v in entry.data.items() if k != CONF_LOCK_VALVE}, options=options, version=3)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ThermGenieConfigEntry) -> bool:
    """Set up one thermostat."""
    store: Store[dict[str, Any]] = Store(hass, 1, f"{DOMAIN}.{entry.entry_id}")
    device = DeviceInfo(identifiers={(DOMAIN, entry.entry_id)}, name=entry.title, manufacturer="ThermGenie", model="Thermostat")
    loaded: object = await store.async_load()
    stored: dict[str, Any] = loaded if isinstance(loaded, dict) else {}

    def restored[T](kind: Callable[[Any], T], data: Any) -> T:
        """Build one of the learners from what was kept. Damaged data must not stop the thermostat, it starts afresh."""
        try:
            return kind(data)
        except Exception:
            _LOGGER.warning("%s: what %s had learned cannot be read, it starts again", entry.title, kind.__name__, exc_info=True)
            return kind(None)

    entry.runtime_data = Runtime(
        store,
        restored(Learner, stored),
        device,
        restored(Optimizer, stored.get("optimizer")),
        model=restored(RoomModel, stored.get("valve_model")),
        feel=restored(FeelLearner, stored.get("feel")),
        airing=restored(AiringLearner, stored.get("airing")),
    )
    await hass.config_entries.async_forward_entry_setups(entry, [Platform.CLIMATE])
    await hass.config_entries.async_forward_entry_setups(entry, HELPERS)
    registry = er.async_get(hass)
    for registered in er.async_entries_for_config_entry(registry, entry.entry_id):
        if registered.unique_id not in entry.runtime_data.unique_ids:
            registry.async_remove(registered.entity_id)
    entry.async_on_unload(entry.add_update_listener(_async_reload))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ThermGenieConfigEntry) -> bool:
    """Unload one thermostat."""
    if not await hass.config_entries.async_unload_platforms(entry, [Platform.CLIMATE, *HELPERS]):
        return False
    # What was learned is written half a minute later. Set up again within that time, the thermostat read
    # the old file and its next save wrote over what was still on its way: so it is written now.
    runtime = entry.runtime_data
    await runtime.store.async_save(runtime.stored())
    return True


async def _async_reload(hass: HomeAssistant, entry: ThermGenieConfigEntry) -> None:
    """Apply changed settings, unless the thermostat has already taken them over."""
    runtime = entry.runtime_data
    if runtime.live_changes:
        runtime.live_changes -= 1
        return
    await hass.config_entries.async_reload(entry.entry_id)


async def async_remove_entry(hass: HomeAssistant, entry: ThermGenieConfigEntry) -> None:
    """A deleted thermostat takes what it had learned with it."""
    await Store[dict[str, Any]](hass, 1, f"{DOMAIN}.{entry.entry_id}").async_remove()
