"""Mốc giờ bắt đầu cho 6 khung giờ TOU (định dạng HH:MM) trên biến tần Deye."""
from __future__ import annotations

from homeassistant.components.text import TextEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import DOMAIN, GROUP_TOU, TOU_TIME_REGS
from .settings import DeyeSettingEntity, DeyeSettingsCoordinator, format_tou_time


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Tạo 6 mốc giờ TOU (mặc định tắt) cho từng biến tần."""
    for subentry_id, station_coord in hass.data[DOMAIN][entry.entry_id].items():
        entities = [
            DeyeTouTimeText(settings_coord, idx + 1)
            for settings_coord in station_coord.settings_coordinators.values()
            for idx in range(6)
        ]
        if entities:
            async_add_entities(entities, config_subentry_id=subentry_id)


class DeyeTouTimeText(DeyeSettingEntity, TextEntity):
    """Mốc giờ bắt đầu của 1 khung giờ TOU (HH:MM, vd 17:30)."""

    _group = GROUP_TOU
    _attr_native_min = 4
    _attr_native_max = 5
    _attr_pattern = r"^([01]\d|2[0-3]):?[0-5]\d$"

    def __init__(self, coordinator: DeyeSettingsCoordinator, slot: int) -> None:
        super().__init__(coordinator, f"tou_slot_{slot}_time")
        self._slot = slot
        self._register = TOU_TIME_REGS[slot - 1]

    @property
    def native_value(self) -> str | None:
        return format_tou_time(self.raw_value)

    async def async_set_value(self, value: str) -> None:
        await self.coordinator.async_write_tou_batch(
            slots=[{"slot": self._slot, "time": value}]
        )
