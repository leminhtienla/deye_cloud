"""Service cho Deye Cloud Inverter: xuất lịch sử CSV/JSON và cài lịch TOU nguyên tử."""
from __future__ import annotations

from datetime import timedelta
import logging
from pathlib import Path
import re
from typing import Any

import voluptuous as vol

from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
    callback,
)
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv, device_registry as dr
from homeassistant.util import dt as dt_util

from .api import DeyeCloudApiError
from .const import (
    ATTR_DEVICE_ID,
    ATTR_END_DATE,
    ATTR_INCLUDE_DATA,
    ATTR_START_DATE,
    DOMAIN,
    EXPORT_DIR,
    MAX_INVERTER_HISTORY_DAYS,
    MAX_SOC_LIMIT,
    MAX_STATION_HISTORY_DAYS,
    MAX_TOU_POWER_W,
    MIN_SOC_LIMIT,
    SERVICE_EXPORT_HISTORY,
    SERVICE_SET_TOU_SCHEDULE,
)
from .coordinator import DeyeStationCoordinator
from .history import (
    STATION_COLUMNS,
    build_inverter_columns,
    parse_inverter_day,
    parse_station_day,
    write_export_files,
)

_LOGGER = logging.getLogger(__name__)

_EXPORT_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_DEVICE_ID): cv.string,
        vol.Optional(ATTR_START_DATE): cv.date,
        vol.Optional(ATTR_END_DATE): cv.date,
        vol.Optional(ATTR_INCLUDE_DATA, default=False): cv.boolean,
    }
)

_TOU_SLOT_SCHEMA = vol.Schema(
    {
        vol.Required("slot"): vol.All(vol.Coerce(int), vol.Range(min=1, max=6)),
        vol.Optional("time"): cv.string,
        vol.Optional("power_w"): vol.All(vol.Coerce(int), vol.Range(min=0, max=MAX_TOU_POWER_W)),
        vol.Optional("soc_pct"): vol.All(vol.Coerce(int), vol.Range(min=MIN_SOC_LIMIT, max=MAX_SOC_LIMIT)),
        vol.Optional("voltage_v"): vol.All(vol.Coerce(float), vol.Range(min=40.0, max=60.0)),
        vol.Optional("grid_charge"): cv.boolean,
        vol.Optional("gen_charge"): cv.boolean,
    }
)

_SET_TOU_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_DEVICE_ID): cv.string,
        vol.Optional("enabled"): cv.boolean,
        vol.Optional("slots", default=[]): [_TOU_SLOT_SCHEMA],
    }
)


def _resolve_device(
    hass: HomeAssistant, device_id: str
) -> tuple[str, int, DeyeStationCoordinator]:
    """Xác định loại thiết bị ('station' hoặc 'inverter'), ID Deye và coordinator."""
    device = dr.async_get(hass).async_get(device_id)
    identifiers = [
        ident[1]
        for ident in (device.identifiers if device else ())
        if ident[0] == DOMAIN
    ]
    if not identifiers:
        raise ServiceValidationError("Thiết bị đã chọn không thuộc Deye Cloud")

    raw_id = identifiers[0]
    if raw_id.startswith("station_"):
        station_id = int(raw_id.removeprefix("station_"))
        for entry_coords in hass.data.get(DOMAIN, {}).values():
            for coord in entry_coords.values():
                if coord.station_id == station_id:
                    return "station", station_id, coord
    elif raw_id.startswith("inverter_"):
        inv_id = int(raw_id.removeprefix("inverter_"))
        for entry_coords in hass.data.get(DOMAIN, {}).values():
            for coord in entry_coords.values():
                if inv_id in coord.inverters_meta or (
                    coord.data and inv_id in coord.data.inverters_meta
                ):
                    return "inverter", inv_id, coord

    raise ServiceValidationError("Thiết bị Deye đã chọn chưa sẵn sàng")


async def _async_export_history(call: ServiceCall) -> ServiceResponse:
    """Xuất lịch sử CSV + JSON cho thiết bị cấp Trạm (5 phút) hoặc Biến tần (3 phút)."""
    hass = call.hass
    kind, target_id, coord = _resolve_device(hass, call.data[ATTR_DEVICE_ID])
    max_days = MAX_STATION_HISTORY_DAYS if kind == "station" else MAX_INVERTER_HISTORY_DAYS

    today = dt_util.now().date()
    end = call.data.get(ATTR_END_DATE, today)
    default_span = min(6, max_days - 1)
    start = call.data.get(ATTR_START_DATE, end - timedelta(days=default_span))

    if start > end:
        raise ServiceValidationError("Ngày đầu phải trước hoặc trùng ngày cuối")
    if end > today:
        raise ServiceValidationError("Ngày cuối không được ở tương lai")
    count = (end - start).days + 1
    if count > max_days:
        raise ServiceValidationError(
            f"Chỉ lấy tối đa {max_days} ngày mỗi lần (đang chọn {count} ngày)"
        )

    tz_name = str(hass.config.time_zone or "Asia/Ho_Chi_Minh")
    rows: list[dict[str, Any]] = []
    days: list[dict[str, Any]] = []
    field_meta: dict[str, dict[str, str]] = {}

    if kind == "station":
        for offset in range(count):
            day = start + timedelta(days=offset)
            try:
                payload = await coord.api.async_get_station_day_history(target_id, day)
            except DeyeCloudApiError as err:
                raise HomeAssistantError(
                    f"Không lấy được lịch sử trạm ngày {day.isoformat()}: {err}"
                ) from err
            day_rows, summary = parse_station_day(day, payload, tz_name)
            rows.extend(day_rows)
            days.append(summary)
        columns = list(STATION_COLUMNS)
        safe_name = re.sub(r"[^A-Za-z0-9_-]", "_", f"station_{target_id}")
        interval_s = 300
    else:
        all_fields: set[str] = set()
        for offset in range(count):
            day = start + timedelta(days=offset)
            try:
                series_list = await coord.api.async_get_device_day_history(target_id, day)
            except DeyeCloudApiError as err:
                raise HomeAssistantError(
                    f"Không lấy được lịch sử biến tần ngày {day.isoformat()}: {err}"
                ) from err
            day_rows, meta, summary = parse_inverter_day(day, series_list, tz_name)
            rows.extend(day_rows)
            days.append(summary)
            field_meta.update(meta)
            all_fields.update(meta.keys())
        columns = build_inverter_columns(all_fields)
        inv_meta = coord.inverters_meta.get(target_id) or {}
        sn = str(inv_meta.get("device_sn") or target_id)
        safe_name = re.sub(r"[^A-Za-z0-9_-]", "_", f"inverter_{sn}")
        interval_s = 180

    if not rows:
        raise HomeAssistantError(
            f"Máy chủ không có dữ liệu từ {start.isoformat()} đến {end.isoformat()}"
        )

    csv_path = Path(
        hass.config.path(
            EXPORT_DIR,
            f"deye_{safe_name}_{start.isoformat()}_{end.isoformat()}.csv",
        )
    )
    meta_doc: dict[str, Any] = {
        "kind": kind,
        "station_id": coord.station_id,
        "station_name": coord.station_name,
        "target_id": target_id,
        "start_date": start.isoformat(),
        "end_date": end.isoformat(),
        "sample_interval_s": interval_s,
        "timezone": tz_name,
        "rows": len(rows),
        "columns": columns,
        "notes": [
            "battery_power_w / B_P1: âm (<0) = đang sạc vào pin, dương (>0) = đang xả ra.",
            "wire_power_w / PG_Pt1: dương (>0) = mua từ lưới, âm (<0) = bán lên lưới.",
        ],
        "days": days,
    }
    if field_meta:
        meta_doc["field_descriptions"] = field_meta

    try:
        await hass.async_add_executor_job(
            write_export_files, csv_path, rows, columns, meta_doc
        )
    except OSError as err:
        raise HomeAssistantError(f"Không ghi được file {csv_path}: {err}") from err

    response: dict[str, Any] = {
        "kind": kind,
        "target_id": target_id,
        "file": str(csv_path),
        "description_file": str(csv_path.with_suffix(".json")),
        "rows": len(rows),
        "columns": len(columns),
        "days": days,
    }
    if call.data[ATTR_INCLUDE_DATA]:
        response["data"] = rows
    return response


async def _async_set_tou_schedule(call: ServiceCall) -> ServiceResponse:
    """Cập nhật đồng bộ nhiều khung giờ TOU trong 1 lệnh s_cnjgzms2 duy nhất."""
    kind, target_id, coord = _resolve_device(call.hass, call.data[ATTR_DEVICE_ID])
    if kind != "inverter":
        raise ServiceValidationError(
            "Hãy chọn đúng thiết bị biến tần (ưu tiên máy Master M1), không chọn thiết bị trạm"
        )
    settings_coord = coord.settings_coordinators.get(target_id)
    if settings_coord is None:
        raise ServiceValidationError("Biến tần chưa hỗ trợ cài đặt từ xa")

    enabled = call.data.get("enabled")
    slots = call.data.get("slots") or []
    if enabled is None and not slots:
        raise ServiceValidationError("Cần truyền ít nhất enabled hoặc danh sách slots")

    updated = await settings_coord.async_write_tou_batch(
        enabled=enabled, slots=slots
    )
    return {
        "device_id": target_id,
        "tou_enabled": updated.get("0092-1") == "1",
        "slots": [
            {
                "slot": idx + 1,
                "time": updated.get(f"00{0x94 + idx:02X}", ""),
                "power_w": updated.get(f"00{0x9A + idx:02X}", ""),
                "voltage_v": updated.get(f"00{0xA0 + idx:02X}", ""),
                "soc_pct": updated.get(f"00{0xA6 + idx:02X}", ""),
                "grid_charge": updated.get(f"00{0xAC + idx:02X}-1") == "1",
            }
            for idx in range(6)
        ],
    }


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    """Đăng ký các service dùng chung cho Deye Cloud."""
    if not hass.services.has_service(DOMAIN, SERVICE_EXPORT_HISTORY):
        hass.services.async_register(
            DOMAIN,
            SERVICE_EXPORT_HISTORY,
            _async_export_history,
            schema=_EXPORT_SCHEMA,
            supports_response=SupportsResponse.OPTIONAL,
        )
    if not hass.services.has_service(DOMAIN, SERVICE_SET_TOU_SCHEDULE):
        hass.services.async_register(
            DOMAIN,
            SERVICE_SET_TOU_SCHEDULE,
            _async_set_tou_schedule,
            schema=_SET_TOU_SCHEMA,
            supports_response=SupportsResponse.OPTIONAL,
        )
