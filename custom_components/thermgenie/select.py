"""What heats a room, the value it is regulated on and how the regulation is tuned."""

from homeassistant.components.select import SelectEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import ThermGenieConfigEntry
from .const import DEFAULTS
from .entity import SettingEntity
from .settings import SELECTS


# Push only: nothing is polled, and the actions decide for themselves when a device is written.
PARALLEL_UPDATES = 0


async def async_setup_entry(hass: HomeAssistant, entry: ThermGenieConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    conf = {**DEFAULTS, **entry.data, **entry.options}
    entry.runtime_data.add(async_add_entities, [SettingSelect(entry, setting) for setting in SELECTS if setting.applies(conf)])


class SettingSelect(SettingEntity, SelectEntity):
    @property
    def options(self) -> list[str]:
        return list(self.setting.options)

    @property
    def current_option(self) -> str:
        option: str = self.conf[self.setting.key]
        return option

    async def async_select_option(self, option: str) -> None:
        await self._async_save({self.setting.key: option})
