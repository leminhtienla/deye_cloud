"""Đọc và ghi cài đặt biến tần Deye từ xa qua order-s/order/action (nhóm G1114).

Nguyên tắc an toàn:
1. Toàn bộ entity cài đặt mặc định TẮT (_attr_entity_registry_enabled_default = False).
   Với hệ 2 máy song song (như BETA: M1 + S2), chỉ bật cài đặt ở máy Master (M1).
2. Polling định kỳ (10 phút) chỉ đọc cache gần nhất trên máy chủ (last/batchParam/group),
   KHÔNG gửi lệnh Modbus xuống biến tần.
3. Trước MỌI lệnh ghi (s_dcsz / s_cnjgzms / s_cnjgzms2), luôn đọc trực tiếp nhóm đó từ
   biến tần (r_dcsz / r_cnjgzms / r_cnjgzms2), giữ nguyên toàn bộ thanh ghi khác và chỉ
   thay đúng trường người dùng yêu cầu.
"""
from __future__ import annotations

import asyncio
from datetime import timedelta
import logging
import re
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.update_coordinator import (
    CoordinatorEntity,
    DataUpdateCoordinator,
    UpdateFailed,
)

from .api import DeyeCloudApi, DeyeCloudApiError
from .const import (
    BATTERY_INT_VALUE_KEYS,
    BATTERY_READ_KEYS,
    BATTERY_WRITE_KEYS,
    CODE_READ_BATTERY,
    CONF_EMAIL,
    CODE_READ_TOU,
    CODE_READ_WORK_MODE,
    CODE_WRITE_BATTERY,
    CODE_WRITE_TOU,
    CODE_WRITE_WORK_MODE,
    DEFAULT_CODE_GROUP,
    GROUP_BATTERY,
    GROUP_TOU,
    GROUP_WORK_MODE,
    MAX_SOC_LIMIT,
    MAX_TOU_POWER_W,
    MIN_SOC_LIMIT,
    REG_BATT_LOW_SOC,
    REG_TOU_ENABLE,
    REG_TOU_WEEK_MASK,
    SETTINGS_SCAN_INTERVAL,
    TOU_ENABLE_REGS,
    TOU_POWER_REGS,
    TOU_READ_KEYS,
    TOU_SOC_REGS,
    TOU_TIME_REGS,
    TOU_VOLT_REGS,
    TOU_WRITE_KEYS,
    WORK_MODE_KEYS,
)
from .sensor import inverter_device_info

_LOGGER = logging.getLogger(__name__)
_TIME_RE = re.compile(r"^(\d{2}):?(\d{2})$")


def normalize_tou_time(raw: str) -> str:
    """Chuyển 'HH:MM' hoặc 'HHMM' thành chuỗi 4 chữ số 'HHMM' hợp lệ (0000..2359)."""
    match = _TIME_RE.match(raw.strip())
    if not match:
        raise ValueError(f"Định dạng giờ không hợp lệ '{raw}' (cần HH:MM, vd 17:30)")
    hour, minute = int(match.group(1)), int(match.group(2))
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ValueError(f"Giờ vượt phạm vi hợp lệ: {hour:02d}:{minute:02d}")
    return f"{hour:02d}{minute:02d}"


def format_tou_time(raw: str | None) -> str | None:
    """Chuyển '1730' -> '17:30' để hiển thị trên Home Assistant."""
    if not raw:
        return None
    s = str(raw).strip().zfill(4)
    if len(s) == 4 and s.isdigit():
        return f"{s[:2]}:{s[2:]}"
    return s


def _safe_int(val: Any, default: int = 0) -> int:
    try:
        return int(float(val))
    except (TypeError, ValueError):
        return default


def _build_battery_input_param(
    live: dict[str, str], updates: dict[str, str]
) -> dict[str, dict[str, Any]]:
    """Tạo inputParam chuẩn s_dcsz (giữ nguyên toàn bộ 19 khóa, khớp HAR2[17])."""
    merged = {**live, **updates}
    result: dict[str, dict[str, Any]] = {}
    for key in BATTERY_WRITE_KEYS:
        raw_val = merged.get(key)
        if raw_val is None:
            continue
        if key in BATTERY_INT_VALUE_KEYS:
            result[key] = {"v": _safe_int(raw_val)}
        else:
            result[key] = {"v": str(raw_val)}
    return result


def _build_work_mode_input_param(
    live: dict[str, str], updates: dict[str, str]
) -> dict[str, dict[str, Any]]:
    """Tạo inputParam chuẩn s_cnjgzms."""
    merged = {**live, **updates}
    result: dict[str, dict[str, Any]] = {}
    for key in WORK_MODE_KEYS:
        raw_val = merged.get(key)
        if raw_val is not None:
            result[key] = {"v": str(raw_val)}
    return result


def _build_tou_input_param(
    live: dict[str, str], updates: dict[str, str]
) -> dict[str, dict[str, Any]]:
    """Tạo inputParam chuẩn s_cnjgzms2 (giữ nguyên toàn bộ 70 khóa, khớp HAR2[34])."""
    merged = {**live, **updates}
    result: dict[str, dict[str, Any]] = {}
    for key in TOU_WRITE_KEYS:
        raw_val = merged.get(key)
        if raw_val is not None:
            result[key] = {"v": str(raw_val)}
    return result


class DeyeSettingsCoordinator(DataUpdateCoordinator[dict[str, dict[str, str]]]):
    """Coordinator giữ các nhóm thanh ghi cài đặt (dcsz, cnjgzms, cnjgzms2) của 1 máy."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        api: DeyeCloudApi,
        station_id: int,
        station_name: str,
        inverter_meta: dict[str, Any],
        *,
        station_device_id: str | None = None,
    ) -> None:
        self.api = api
        self.station_id = int(station_id)
        self.station_name = station_name
        self.account_email = str(entry.data.get(CONF_EMAIL, "")).strip()
        self.station_device_id = station_device_id
        self.meta = dict(inverter_meta)
        self.device_id = int(inverter_meta["device_id"])
        self.device_sn = str(inverter_meta["device_sn"])
        self.gateway_id = int(inverter_meta["gateway_id"])
        self.gateway_sn = str(inverter_meta["gateway_sn"])
        self.product_id = str(inverter_meta["product_id"])
        self._code_group: str | None = None
        self._lock = asyncio.Lock()

        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"deye_cloud_settings_{self.device_id}",
            update_interval=timedelta(seconds=SETTINGS_SCAN_INTERVAL),
        )

    async def _async_resolve_code_group(self) -> str:
        if self._code_group:
            return self._code_group
        try:
            info = await self.api.async_get_device_codes(self.product_id, self.device_id)
            batch = info.get("batch") if isinstance(info, dict) else None
            if isinstance(batch, dict) and batch.get("group"):
                self._code_group = str(batch["group"])
                return self._code_group
        except DeyeCloudApiError as err:
            _LOGGER.debug("Không tra được codeGroup cho %s: %s", self.device_sn, err)
        self._code_group = DEFAULT_CODE_GROUP
        return self._code_group

    async def _async_update_data(self) -> dict[str, dict[str, str]]:
        """Đọc cache từ server (last/batchParam/group) — không gửi lệnh xuống biến tần."""
        try:
            return await self.api.async_get_cached_settings(self.device_id)
        except DeyeCloudApiError as err:
            raise UpdateFailed(
                f"Lỗi đọc cache cài đặt biến tần {self.device_sn}: {err}"
            ) from err

    def get_register(self, group: str, key: str) -> str | None:
        return (self.data or {}).get(group, {}).get(key)

    async def _async_read_group_live(
        self, group: str, read_code: str, read_keys: tuple[str, ...]
    ) -> dict[str, str]:
        code_group = await self._async_resolve_code_group()
        return await self.api.async_read_setting_group(
            code_group=code_group,
            read_code=read_code,
            read_keys=read_keys,
            device_id=self.device_id,
            device_sn=self.device_sn,
            gateway_id=self.gateway_id,
            gateway_sn=self.gateway_sn,
            product_id=self.product_id,
        )

    def _merge_local_group(self, group: str, values: dict[str, str]) -> None:
        updated = dict(self.data or {})
        updated[group] = dict(values)
        self.async_set_updated_data(updated)

    async def async_reread_all(self) -> None:
        """Gửi lệnh đọc trực tiếp cả 3 nhóm (Pin, Chế độ, Lịch TOU) từ biến tần."""
        async with self._lock:
            merged = dict(self.data or {})
            try:
                for grp, code, keys in (
                    (GROUP_BATTERY, CODE_READ_BATTERY, BATTERY_READ_KEYS),
                    (GROUP_WORK_MODE, CODE_READ_WORK_MODE, WORK_MODE_KEYS),
                    (GROUP_TOU, CODE_READ_TOU, TOU_READ_KEYS),
                ):
                    merged[grp] = await self._async_read_group_live(grp, code, keys)
            except DeyeCloudApiError as err:
                raise HomeAssistantError(
                    f"Không đọc được cài đặt từ biến tần {self.device_sn}: {err}"
                ) from err
            self.async_set_updated_data(merged)

    async def async_write_battery(self, updates: dict[str, str]) -> dict[str, str]:
        """Đọc sống r_dcsz -> ghép thay đổi -> ghi s_dcsz."""
        async with self._lock:
            try:
                live = await self._async_read_group_live(
                    GROUP_BATTERY, CODE_READ_BATTERY, BATTERY_READ_KEYS
                )
                input_param = _build_battery_input_param(live, updates)
                code_group = await self._async_resolve_code_group()
                await self.api.async_write_setting_group(
                    code_group=code_group,
                    write_code=CODE_WRITE_BATTERY,
                    input_param=input_param,
                    device_id=self.device_id,
                    device_sn=self.device_sn,
                    gateway_id=self.gateway_id,
                    gateway_sn=self.gateway_sn,
                    product_id=self.product_id,
                )
                new_group = {**live, **{k: str(v) for k, v in updates.items()}}
                self._merge_local_group(GROUP_BATTERY, new_group)
                _LOGGER.info(
                    "Deye %s: đã cập nhật cài đặt pin %s", self.device_sn, updates
                )
                return new_group
            except DeyeCloudApiError as err:
                await self.async_refresh()
                raise HomeAssistantError(f"Không ghi được cài đặt pin: {err}") from err

    async def async_write_work_mode(self, updates: dict[str, str]) -> dict[str, str]:
        """Đọc sống r_cnjgzms -> ghép thay đổi -> ghi s_cnjgzms."""
        async with self._lock:
            try:
                live = await self._async_read_group_live(
                    GROUP_WORK_MODE, CODE_READ_WORK_MODE, WORK_MODE_KEYS
                )
                input_param = _build_work_mode_input_param(live, updates)
                code_group = await self._async_resolve_code_group()
                await self.api.async_write_setting_group(
                    code_group=code_group,
                    write_code=CODE_WRITE_WORK_MODE,
                    input_param=input_param,
                    device_id=self.device_id,
                    device_sn=self.device_sn,
                    gateway_id=self.gateway_id,
                    gateway_sn=self.gateway_sn,
                    product_id=self.product_id,
                )
                new_group = {**live, **{k: str(v) for k, v in updates.items()}}
                self._merge_local_group(GROUP_WORK_MODE, new_group)
                _LOGGER.info(
                    "Deye %s: đã cập nhật chế độ làm việc %s", self.device_sn, updates
                )
                return new_group
            except DeyeCloudApiError as err:
                await self.async_refresh()
                raise HomeAssistantError(
                    f"Không ghi được chế độ làm việc: {err}"
                ) from err

    async def async_write_tou_batch(
        self,
        *,
        enabled: bool | None = None,
        slots: list[dict[str, Any]] | None = None,
    ) -> dict[str, str]:
        """Đọc sống r_cnjgzms2 -> ghép đồng bộ lịch TOU -> ghi 1 lệnh s_cnjgzms2."""
        async with self._lock:
            try:
                live = await self._async_read_group_live(
                    GROUP_TOU, CODE_READ_TOU, TOU_READ_KEYS
                )
                updates: dict[str, str] = {}
                low_soc = _safe_int(live.get(REG_BATT_LOW_SOC), MIN_SOC_LIMIT)

                if enabled is not None:
                    cur_mask = _safe_int(live.get(REG_TOU_WEEK_MASK), 255)
                    if enabled:
                        # Giữ các ngày đã bật; nếu chưa bật ngày nào thì bật cả 7 ngày (255)
                        new_mask = (cur_mask | 1) if (cur_mask & 0xFE) else 255
                        updates[REG_TOU_ENABLE] = "1"
                        updates[REG_TOU_WEEK_MASK] = str(new_mask)
                    else:
                        updates[REG_TOU_ENABLE] = "0"
                        updates[REG_TOU_WEEK_MASK] = str(cur_mask & ~1)

                for item in slots or []:
                    idx = int(item["slot"]) - 1
                    if not (0 <= idx <= 5):
                        raise ValueError(f"Số thứ tự khung giờ phải từ 1 đến 6 (nhận {item['slot']})")
                    if "time" in item and item["time"] is not None:
                        updates[TOU_TIME_REGS[idx]] = normalize_tou_time(str(item["time"]))
                    if "power_w" in item and item["power_w"] is not None:
                        pwr = max(0, min(MAX_TOU_POWER_W, int(item["power_w"])))
                        updates[TOU_POWER_REGS[idx]] = str(pwr)
                    if "soc_pct" in item and item["soc_pct"] is not None:
                        soc = max(low_soc, min(MAX_SOC_LIMIT, int(item["soc_pct"])))
                        updates[TOU_SOC_REGS[idx]] = str(soc)
                    if "voltage_v" in item and item["voltage_v"] is not None:
                        updates[TOU_VOLT_REGS[idx]] = f"{float(item['voltage_v']):g}"

                    en_reg = TOU_ENABLE_REGS[idx]
                    if "grid_charge" in item or "gen_charge" in item:
                        mask = _safe_int(updates.get(en_reg, live.get(en_reg)), 0)
                        if "grid_charge" in item and item["grid_charge"] is not None:
                            g_on = bool(item["grid_charge"])
                            mask = (mask | 1) if g_on else (mask & ~1)
                            updates[f"{en_reg}-1"] = "1" if g_on else "0"
                        if "gen_charge" in item and item["gen_charge"] is not None:
                            gen_on = bool(item["gen_charge"])
                            mask = (mask | 2) if gen_on else (mask & ~2)
                            updates[f"{en_reg}-2"] = "1" if gen_on else "0"
                        updates[en_reg] = str(mask)

                if not updates:
                    return live

                input_param = _build_tou_input_param(live, updates)
                code_group = await self._async_resolve_code_group()
                await self.api.async_write_setting_group(
                    code_group=code_group,
                    write_code=CODE_WRITE_TOU,
                    input_param=input_param,
                    device_id=self.device_id,
                    device_sn=self.device_sn,
                    gateway_id=self.gateway_id,
                    gateway_sn=self.gateway_sn,
                    product_id=self.product_id,
                )
                new_group = {**live, **updates}
                self._merge_local_group(GROUP_TOU, new_group)
                _LOGGER.info(
                    "Deye %s: đã cập nhật lịch TOU (%d khóa thay đổi)",
                    self.device_sn,
                    len(updates),
                )
                return new_group
            except (DeyeCloudApiError, ValueError) as err:
                await self.async_refresh()
                raise HomeAssistantError(f"Không ghi được lịch TOU: {err}") from err


class DeyeSettingEntity(CoordinatorEntity[DeyeSettingsCoordinator]):
    """Lớp cơ sở cho mọi entity cài đặt: mặc định TẮT, chỉ bật khi người dùng chọn."""

    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.CONFIG
    _attr_entity_registry_enabled_default = False
    _group: str | None = None
    _register: str | None = None

    def __init__(self, coordinator: DeyeSettingsCoordinator, key: str) -> None:
        super().__init__(coordinator)
        self._attr_translation_key = key
        self._attr_unique_id = f"inverter_{coordinator.device_id}_{key}"
        self._attr_device_info = inverter_device_info(
            coordinator.station_id,
            coordinator.station_name,
            coordinator.meta,
            account_email=coordinator.account_email,
            via_device_id=coordinator.station_device_id,
        )

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if self.coordinator.data is None:
            await self.coordinator.async_request_refresh()

    @property
    def raw_value(self) -> str | None:
        if not self._group or not self._register:
            return None
        return self.coordinator.get_register(self._group, self._register)

    @property
    def available(self) -> bool:
        return super().available and (
            self._register is None or self.raw_value is not None
        )
