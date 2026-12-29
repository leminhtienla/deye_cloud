"""Các entity kiểu số cho cài đặt pin, chế độ và lịch TOU 6 khung giờ của Deye."""
from __future__ import annotations

from dataclasses import dataclass

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import PERCENTAGE, UnitOfElectricCurrent, UnitOfPower
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import (
    DOMAIN,
    GROUP_BATTERY,
    GROUP_TOU,
    GROUP_WORK_MODE,
    MAX_CURRENT_A,
    MAX_SOC_LIMIT,
    MAX_TOU_POWER_W,
    MIN_SOC_LIMIT,
    REG_BATT_LOW_SOC,
    REG_BATT_RESTART_SOC,
    REG_BATT_SHUTDOWN_SOC,
    REG_GRID_CHARGE_CURRENT,
    REG_GRID_CHARGE_START_SOC,
    REG_MAX_CHARGE_CURRENT,
    REG_MAX_DISCHARGE_CURRENT,
    REG_ZERO_EXPORT_POWER,
    TOU_POWER_REGS,
    TOU_SOC_REGS,
)
from .settings import DeyeSettingEntity, DeyeSettingsCoordinator


@dataclass(frozen=True)
class _NumberSpec:
    key: str
    group: str
    register: str
    min_val: float
    max_val: float
    step: float
    unit: str
    tou_slot: int | None = None
    tou_field: str | None = None


_SPECS: tuple[_NumberSpec, ...] = (
    # Cài đặt pin (dcsz)
    _NumberSpec("max_charge_current", GROUP_BATTERY, REG_MAX_CHARGE_CURRENT, 0, MAX_CURRENT_A, 5, UnitOfElectricCurrent.AMPERE),
    _NumberSpec("max_discharge_current", GROUP_BATTERY, REG_MAX_DISCHARGE_CURRENT, 0, MAX_CURRENT_A, 5, UnitOfElectricCurrent.AMPERE),
    _NumberSpec("grid_charge_current", GROUP_BATTERY, REG_GRID_CHARGE_CURRENT, 0, 300, 5, UnitOfElectricCurrent.AMPERE),
    _NumberSpec("grid_charge_start_soc", GROUP_BATTERY, REG_GRID_CHARGE_START_SOC, MIN_SOC_LIMIT, MAX_SOC_LIMIT, 1, PERCENTAGE),
    _NumberSpec("battery_low_soc", GROUP_BATTERY, REG_BATT_LOW_SOC, 10, 50, 1, PERCENTAGE),
    _NumberSpec("battery_restart_soc", GROUP_BATTERY, REG_BATT_RESTART_SOC, 15, 80, 1, PERCENTAGE),
    _NumberSpec("battery_shutdown_soc", GROUP_BATTERY, REG_BATT_SHUTDOWN_SOC, MIN_SOC_LIMIT, 40, 1, PERCENTAGE),
    # Chế độ làm việc (cnjgzms)
    _NumberSpec("zero_export_power", GROUP_WORK_MODE, REG_ZERO_EXPORT_POWER, 0, 500, 10, UnitOfPower.WATT),
    # Lịch TOU 6 khung giờ — SOC & Công suất (cnjgzms2)
    *(
        _NumberSpec(
            f"tou_slot_{idx + 1}_soc",
            GROUP_TOU,
            TOU_SOC_REGS[idx],
            MIN_SOC_LIMIT,
            MAX_SOC_LIMIT,
            1,
            PERCENTAGE,
            tou_slot=idx + 1,
            tou_field="soc_pct",
        )
        for idx in range(6)
    ),
    *(
        _NumberSpec(
            f"tou_slot_{idx + 1}_power",
            GROUP_TOU,
            TOU_POWER_REGS[idx],
            0,
            MAX_TOU_POWER_W,
            100,
            UnitOfPower.WATT,
            tou_slot=idx + 1,
            tou_field="power_w",
        )
        for idx in range(6)
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Tạo entity cài đặt kiểu số (mặc định tắt) cho từng biến tần."""
    for subentry_id, station_coord in hass.data[DOMAIN][entry.entry_id].items():
        entities = [
            DeyeSettingNumber(settings_coord, spec)
            for settings_coord in station_coord.settings_coordinators.values()
            for spec in _SPECS
        ]
        if entities:
            async_add_entities(entities, config_subentry_id=subentry_id)


class DeyeSettingNumber(DeyeSettingEntity, NumberEntity):
    """Một tham số số đọc/ghi từ xa trên biến tần Deye."""

    _attr_mode = NumberMode.BOX

    def __init__(
        self, coordinator: DeyeSettingsCoordinator, spec: _NumberSpec
    ) -> None:
        super().__init__(coordinator, spec.key)
        self._spec = spec
        self._group = spec.group
        self._register = spec.register
        self._attr_native_min_value = spec.min_val
        self._attr_native_max_value = spec.max_val
        self._attr_native_step = spec.step
        self._attr_native_unit_of_measurement = spec.unit

    @property
    def native_value(self) -> float | None:
        raw = self.raw_value
        if raw is None:
            return None
        try:
            return float(raw)
        except ValueError:
            return None

    async def async_set_native_value(self, value: float) -> None:
        int_val = int(round(value))
        if self._spec.tou_slot is not None and self._spec.tou_field:
            await self.coordinator.async_write_tou_batch(
                slots=[{"slot": self._spec.tou_slot, self._spec.tou_field: int_val}]
            )
            return
        if self._spec.group == GROUP_BATTERY:
            await self.coordinator.async_write_battery({self._spec.register: str(int_val)})
            return
        if self._spec.group == GROUP_WORK_MODE:
            await self.coordinator.async_write_work_mode({self._spec.register: str(int_val)})
