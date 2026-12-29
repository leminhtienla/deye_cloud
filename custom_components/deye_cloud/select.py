"""Chọn chế độ làm việc và ưu tiên năng lượng của biến tần Deye."""
from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import DOMAIN, GROUP_WORK_MODE, REG_ENERGY_PATTERN, REG_WORK_MODE
from .settings import DeyeSettingEntity, DeyeSettingsCoordinator

_WORK_MODES = {
    "0": "selling_first",
    "1": "zero_export_to_load",
    "2": "zero_export_to_ct",
}
_ENERGY_PATTERNS = {
    "0": "battery_first",
    "1": "load_first",
}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Tạo entity select cài đặt (mặc định tắt) cho từng biến tần."""
    for subentry_id, station_coord in hass.data[DOMAIN][entry.entry_id].items():
        entities: list[SelectEntity] = []
        for settings_coord in station_coord.settings_coordinators.values():
            entities.extend(
                [
                    DeyeSettingSelect(
                        settings_coord, "work_mode", REG_WORK_MODE, _WORK_MODES
                    ),
                    DeyeSettingSelect(
                        settings_coord,
                        "energy_pattern",
                        REG_ENERGY_PATTERN,
                        _ENERGY_PATTERNS,
                    ),
                ]
            )
        if entities:
            async_add_entities(entities, config_subentry_id=subentry_id)


class DeyeSettingSelect(DeyeSettingEntity, SelectEntity):
    """Entity chọn danh sách trong nhóm chế độ làm việc (cnjgzms)."""

    _group = GROUP_WORK_MODE

    def __init__(
        self,
        coordinator: DeyeSettingsCoordinator,
        key: str,
        register: str,
        mapping: dict[str, str],
    ) -> None:
        super().__init__(coordinator, key)
        self._register = register
        self._mapping = mapping
        self._attr_options = list(mapping.values())

    @property
    def current_option(self) -> str | None:
        return self._mapping.get(self.raw_value or "")

    async def async_select_option(self, option: str) -> None:
        reg_val = next(k for k, v in self._mapping.items() if v == option)
        await self.coordinator.async_write_work_mode({self._register: reg_val})
