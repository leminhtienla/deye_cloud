"""Các công tắc cài đặt sạc lưới, bán điện và lịch TOU 6 khung giờ của Deye."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import (
    DOMAIN,
    GROUP_BATTERY,
    GROUP_TOU,
    GROUP_WORK_MODE,
    REG_GRID_CHARGE_ENABLE,
    REG_SOLAR_SELL,
    REG_TOU_ENABLE,
    TOU_ENABLE_REGS,
)
from .settings import DeyeSettingEntity, DeyeSettingsCoordinator


@dataclass(frozen=True)
class _SwitchSpec:
    key: str
    group: str
    register: str
    tou_master: bool = False
    tou_slot: int | None = None


_SPECS: tuple[_SwitchSpec, ...] = (
    _SwitchSpec("grid_charge_enable", GROUP_BATTERY, REG_GRID_CHARGE_ENABLE),
    _SwitchSpec("solar_sell", GROUP_WORK_MODE, REG_SOLAR_SELL),
    _SwitchSpec("tou_enabled", GROUP_TOU, REG_TOU_ENABLE, tou_master=True),
    *(
        _SwitchSpec(
            f"tou_slot_{idx + 1}_grid_charge",
            GROUP_TOU,
            f"{TOU_ENABLE_REGS[idx]}-1",
            tou_slot=idx + 1,
        )
        for idx in range(6)
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Tạo công tắc cài đặt (mặc định tắt) cho từng biến tần."""
    for subentry_id, station_coord in hass.data[DOMAIN][entry.entry_id].items():
        entities = [
            DeyeSettingSwitch(settings_coord, spec)
            for settings_coord in station_coord.settings_coordinators.values()
            for spec in _SPECS
        ]
        if entities:
            async_add_entities(entities, config_subentry_id=subentry_id)


class DeyeSettingSwitch(DeyeSettingEntity, SwitchEntity):
    """Công tắc bật/tắt một tính năng trên biến tần Deye."""

    def __init__(
        self, coordinator: DeyeSettingsCoordinator, spec: _SwitchSpec
    ) -> None:
        super().__init__(coordinator, spec.key)
        self._spec = spec
        self._group = spec.group
        self._register = spec.register

    @property
    def is_on(self) -> bool | None:
        raw = self.raw_value
        if raw is None:
            return None
        return raw == "1"

    async def _async_set(self, turn_on: bool) -> None:
        if self._spec.tou_master:
            await self.coordinator.async_write_tou_batch(enabled=turn_on)
            return
        if self._spec.tou_slot is not None:
            await self.coordinator.async_write_tou_batch(
                slots=[{"slot": self._spec.tou_slot, "grid_charge": turn_on}]
            )
            return
        val = "1" if turn_on else "0"
        if self._spec.group == GROUP_BATTERY:
            await self.coordinator.async_write_battery({self._spec.register: val})
        elif self._spec.group == GROUP_WORK_MODE:
            await self.coordinator.async_write_work_mode({self._spec.register: val})

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._async_set(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._async_set(False)
