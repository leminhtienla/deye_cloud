"""Sensor entities cho Deye Cloud Inverter (cấp Trạm và cấp từng Biến tần).

Quy ước dấu (đã đối chiếu trực tiếp từ HAR dữ liệu thật sân BETA 22/12 & 29/12):
- Công suất pin (B_P1 / batteryPower): ÂM (< 0) = đang SẠC vào pin, DƯƠNG (> 0) = đang XẢ ra.
  Tương thích trực tiếp với thẻ Sunsynk Power Flow (invert_power: false).
  Ngoài ra cung cấp thêm 2 sensor không âm riêng: Công suất sạc pin & Công suất xả pin.
- Dòng pin phía biến tần (B_CT / BATC1): ÂM = đang sạc, DƯƠNG = đang xả.
- Dòng BMS (BMS_B_C1): DƯƠNG = đang sạc, ÂM = đang xả (ngược dấu với B_CT).
- Công suất lưới (PG_Pt1 / CT_T_E / wirePower): DƯƠNG (> 0) = MUA từ lưới, ÂM (< 0) = BÁN lên lưới.
- Tải: E_Puse_t1 = Tổng tải = HOMELOAD (tải thường) + UPS_P (tải dự phòng/EPS).
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
import math
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    PERCENTAGE,
    EntityCategory,
    UnitOfApparentPower,
    UnitOfElectricCurrent,
    UnitOfElectricPotential,
    UnitOfEnergy,
    UnitOfFrequency,
    UnitOfPower,
    UnitOfReactivePower,
    UnitOfTemperature,
    UnitOfTime,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import DeyeStationCoordinator, StationSnapshot


def _to_float(val: Any) -> float | None:
    if val in (None, "", "-", "null"):
        return None
    try:
        num = float(val)
    except (TypeError, ValueError):
        return None
    return num if math.isfinite(num) else None


def _to_str(val: Any) -> str | None:
    if val is None:
        return None
    text = str(val).strip()
    return text if text else None


def _first_float(d: dict[str, Any], *keys: str) -> float | None:
    for key in keys:
        v = _to_float(d.get(key))
        if v is not None:
            return v
    return None


def _charge_power(val: Any) -> float | None:
    """Công suất sạc pin không âm (W): B_P1 / batteryPower < 0 là đang sạc."""
    v = _to_float(val)
    if v is None:
        return None
    return round(max(0.0, -v), 1)


def _discharge_power(val: Any) -> float | None:
    """Công suất xả pin không âm (W): B_P1 / batteryPower > 0 là đang xả."""
    v = _to_float(val)
    if v is None:
        return None
    return round(max(0.0, v), 1)


def _grid_import_power(val: Any) -> float | None:
    """Công suất mua lưới không âm (W): > 0 là mua lưới."""
    v = _to_float(val)
    if v is None:
        return None
    return round(max(0.0, v), 1)


def _grid_export_power(val: Any) -> float | None:
    """Công suất bán lưới không âm (W): < 0 là bán lưới."""
    v = _to_float(val)
    if v is None:
        return None
    return round(max(0.0, -v), 1)


_GRID_STATUS_MAP = {"1000": "Static", "1001": "Importing", "1002": "Exporting"}
_BATTERY_STATUS_MAP = {"1000": "Static", "1001": "Charging", "1002": "Discharging"}
_RELAY_STATUS_MAP = {"1000": "Open", "1001": "Closed"}


def _mapped_str(val: Any, mapping: dict[str, str]) -> str | None:
    raw = _to_str(val)
    if raw is None:
        return None
    return mapping.get(raw, raw)


def format_inverter_device_name(
    station_name: str, meta: dict[str, Any], account_email: str = ""
) -> str:
    """Đặt tên thiết bị biến tần rõ ràng kèm mã máy và chủ tài khoản."""
    custom = _to_str(meta.get("device_name"))
    sn = _to_str(meta.get("device_sn")) or str(meta.get("device_id", ""))
    role = _to_str(meta.get("parallel_role"))
    if custom:
        base = custom if sn in custom else f"{custom} ({sn})"
    elif role:
        base = f"Deye {station_name} {role} {sn}"
    else:
        base = f"Deye {station_name} {sn}"
    owner = _to_str(account_email)
    return f"{base} · {owner}" if owner and owner not in base else base


def station_device_info(
    station_id: int, station_name: str, account_email: str = ""
) -> DeviceInfo:
    """DeviceInfo cho thiết bị cấp trạm (tổng hợp mọi biến tần song song)."""
    owner = _to_str(account_email)
    name = f"Deye {station_name} · {owner} ({station_id})" if owner else f"Deye {station_name} ({station_id})"
    return DeviceInfo(
        identifiers={(DOMAIN, f"station_{station_id}")},
        name=name,
        manufacturer="Deye",
        model="DeyeCloud Station",
        serial_number=str(station_id),
    )


def inverter_device_info(
    station_id: int,
    station_name: str,
    meta: dict[str, Any],
    raw: dict[str, Any] | None = None,
    account_email: str = "",
    via_device_id: str | None = None,
) -> DeviceInfo:
    """DeviceInfo cho từng biến tần vật lý."""
    raw = raw or {}
    dev_id = int(meta["device_id"])
    sn = _to_str(meta.get("device_sn")) or _to_str(raw.get("SN1")) or str(dev_id)
    model = (
        _to_str(raw.get("PM1"))
        or _to_str(raw.get("PM1_AAC"))
        or _to_str(raw.get("Inv_Alg"))
        or "Deye Inverter"
    )
    sw = _to_str(raw.get("MAIN")) or _to_str(meta.get("firmware_main"))
    hw = _to_str(raw.get("HMI")) or _to_str(meta.get("firmware_hmi"))
    kwargs: dict[str, Any] = {
        "identifiers": {(DOMAIN, f"inverter_{dev_id}")},
        "name": format_inverter_device_name(station_name, meta, account_email),
        "manufacturer": _to_str(raw.get("INV_MAN")) or "Deye",
        "model": model,
        "serial_number": sn,
        "sw_version": sw,
        "hw_version": hw,
    }
    if via_device_id:
        kwargs["via_device_id"] = via_device_id
    return DeviceInfo(**kwargs)


_W = UnitOfPower.WATT
_KWH = UnitOfEnergy.KILO_WATT_HOUR
_V = UnitOfElectricPotential.VOLT
_A = UnitOfElectricCurrent.AMPERE
_HZ = UnitOfFrequency.HERTZ
_C = UnitOfTemperature.CELSIUS
_VA = UnitOfApparentPower.VOLT_AMPERE
_KVA = UnitOfApparentPower.KILO_VOLT_AMPERE
_VAR = UnitOfReactivePower.VOLT_AMPERE_REACTIVE
_H = UnitOfTime.HOURS

_POWER = SensorDeviceClass.POWER
_ENERGY = SensorDeviceClass.ENERGY
_VOLTAGE = SensorDeviceClass.VOLTAGE
_CURRENT = SensorDeviceClass.CURRENT
_FREQ = SensorDeviceClass.FREQUENCY
_TEMP = SensorDeviceClass.TEMPERATURE
_BATTERY = SensorDeviceClass.BATTERY
_APPARENT = SensorDeviceClass.APPARENT_POWER
_REACTIVE = SensorDeviceClass.REACTIVE_POWER

_MEAS = SensorStateClass.MEASUREMENT
_TOTAL = SensorStateClass.TOTAL_INCREASING
_DIAG = EntityCategory.DIAGNOSTIC
_OFF = {"entity_registry_enabled_default": False}


@dataclass(frozen=True, kw_only=True)
class DeyeStationSensorDescription(SensorEntityDescription):
    """Mô tả sensor cấp trạm (đọc từ operating + display)."""

    value_fn: Callable[[StationSnapshot], Any]


@dataclass(frozen=True, kw_only=True)
class DeyeInverterSensorDescription(SensorEntityDescription):
    """Mô tả sensor cấp biến tần (đọc từ originalData + meta)."""

    value_fn: Callable[[dict[str, Any], dict[str, Any]], Any]


# ======================================================================
# 1. CẢM BIẾN CẤP TRẠM (TỔNG HỢP TOÀN HỆ / NHIỀU MÁY SONG SONG)
# ======================================================================

STATION_SENSORS: tuple[DeyeStationSensorDescription, ...] = (
    # Công suất tức thời (W)
    DeyeStationSensorDescription(
        key="pv_power",
        name="Công suất PV",
        native_unit_of_measurement=_W,
        device_class=_POWER,
        state_class=_MEAS,
        value_fn=lambda s: _first_float(s.operating, "generationPower")
        if s.operating.get("generationPower") is not None
        else _first_float(s.display, "pvPower", "generationPower"),
    ),
    DeyeStationSensorDescription(
        key="load_power",
        name="Công suất tải tổng",
        native_unit_of_measurement=_W,
        device_class=_POWER,
        state_class=_MEAS,
        value_fn=lambda s: _first_float(s.operating, "usePower")
        if s.operating.get("usePower") is not None
        else _first_float(s.display, "usePower"),
    ),
    DeyeStationSensorDescription(
        key="home_load_power",
        name="Công suất tải thường",
        native_unit_of_measurement=_W,
        device_class=_POWER,
        state_class=_MEAS,
        value_fn=lambda s: _to_float(s.display.get("homeLoadPower")),
    ),
    DeyeStationSensorDescription(
        key="ups_load_power",
        name="Công suất tải UPS",
        native_unit_of_measurement=_W,
        device_class=_POWER,
        state_class=_MEAS,
        value_fn=lambda s: _to_float(s.display.get("upsLoadPower")),
    ),
    DeyeStationSensorDescription(
        key="smart_load_power",
        name="Công suất tải thông minh",
        native_unit_of_measurement=_W,
        device_class=_POWER,
        state_class=_MEAS,
        value_fn=lambda s: _to_float(s.display.get("smartLoadPower")),
        **_OFF,
    ),
    DeyeStationSensorDescription(
        key="grid_power",
        name="Công suất lưới",
        native_unit_of_measurement=_W,
        device_class=_POWER,
        state_class=_MEAS,
        value_fn=lambda s: _first_float(s.operating, "wirePower", "gridPower"),
    ),
    DeyeStationSensorDescription(
        key="grid_import_power",
        name="Công suất mua lưới",
        native_unit_of_measurement=_W,
        device_class=_POWER,
        state_class=_MEAS,
        value_fn=lambda s: _grid_import_power(
            s.operating.get("wirePower", s.operating.get("gridPower"))
        ),
    ),
    DeyeStationSensorDescription(
        key="grid_export_power",
        name="Công suất bán lưới",
        native_unit_of_measurement=_W,
        device_class=_POWER,
        state_class=_MEAS,
        value_fn=lambda s: _grid_export_power(
            s.operating.get("wirePower", s.operating.get("gridPower"))
        ),
        **_OFF,
    ),
    DeyeStationSensorDescription(
        key="battery_power",
        name="Công suất pin",
        native_unit_of_measurement=_W,
        device_class=_POWER,
        state_class=_MEAS,
        value_fn=lambda s: _first_float(s.operating, "batteryPower")
        if s.operating.get("batteryPower") is not None
        else _to_float(s.display.get("batteryPower")),
    ),
    DeyeStationSensorDescription(
        key="battery_charge_power",
        name="Công suất sạc pin",
        native_unit_of_measurement=_W,
        device_class=_POWER,
        state_class=_MEAS,
        value_fn=lambda s: _charge_power(s.operating.get("batteryPower")),
    ),
    DeyeStationSensorDescription(
        key="battery_discharge_power",
        name="Công suất xả pin",
        native_unit_of_measurement=_W,
        device_class=_POWER,
        state_class=_MEAS,
        value_fn=lambda s: _discharge_power(s.operating.get("batteryPower")),
    ),
    DeyeStationSensorDescription(
        key="battery_soc",
        name="Dung lượng pin (SOC)",
        native_unit_of_measurement=PERCENTAGE,
        device_class=_BATTERY,
        state_class=_MEAS,
        value_fn=lambda s: _first_float(s.operating, "batterySoc")
        if s.operating.get("batterySoc") is not None
        else _to_float(s.display.get("batterySoc")),
    ),
    DeyeStationSensorDescription(
        key="battery_voltage",
        name="Điện áp pin",
        native_unit_of_measurement=_V,
        device_class=_VOLTAGE,
        state_class=_MEAS,
        value_fn=lambda s: _first_float(s.operating, "batteryBv")
        if s.operating.get("batteryBv") is not None
        else _to_float(s.display.get("batteryBv")),
    ),

    # Điện năng ngày (kWh)
    DeyeStationSensorDescription(
        key="pv_energy_today",
        name="Sản lượng PV hôm nay",
        native_unit_of_measurement=_KWH,
        device_class=_ENERGY,
        state_class=_TOTAL,
        value_fn=lambda s: _to_float(s.operating.get("generationValue")),
    ),
    DeyeStationSensorDescription(
        key="load_energy_today",
        name="Tiêu thụ tải hôm nay",
        native_unit_of_measurement=_KWH,
        device_class=_ENERGY,
        state_class=_TOTAL,
        value_fn=lambda s: _to_float(s.operating.get("useValue")),
    ),
    DeyeStationSensorDescription(
        key="grid_import_today",
        name="Điện mua lưới hôm nay",
        native_unit_of_measurement=_KWH,
        device_class=_ENERGY,
        state_class=_TOTAL,
        value_fn=lambda s: _to_float(s.operating.get("buyValue")),
    ),
    DeyeStationSensorDescription(
        key="grid_export_today",
        name="Điện bán lưới hôm nay",
        native_unit_of_measurement=_KWH,
        device_class=_ENERGY,
        state_class=_TOTAL,
        value_fn=lambda s: _to_float(s.operating.get("gridValue")),
    ),
    DeyeStationSensorDescription(
        key="battery_charge_today",
        name="Điện sạc pin hôm nay",
        native_unit_of_measurement=_KWH,
        device_class=_ENERGY,
        state_class=_TOTAL,
        value_fn=lambda s: _to_float(s.operating.get("chargeValue")),
    ),
    DeyeStationSensorDescription(
        key="battery_discharge_today",
        name="Điện xả pin hôm nay",
        native_unit_of_measurement=_KWH,
        device_class=_ENERGY,
        state_class=_TOTAL,
        value_fn=lambda s: _to_float(s.operating.get("dischargeValue")),
    ),

    # Điện năng lũy kế (ưu tiên *UploadTotal vì khớp tổng bộ đếm thực của các máy)
    DeyeStationSensorDescription(
        key="pv_energy_total",
        name="Tổng sản lượng PV",
        native_unit_of_measurement=_KWH,
        device_class=_ENERGY,
        state_class=_TOTAL,
        value_fn=lambda s: _first_float(
            s.operating, "generationUploadTotal", "generationTotal"
        ),
    ),
    DeyeStationSensorDescription(
        key="load_energy_total",
        name="Tổng tiêu thụ tải",
        native_unit_of_measurement=_KWH,
        device_class=_ENERGY,
        state_class=_TOTAL,
        value_fn=lambda s: _first_float(s.operating, "useUploadTotal", "useTotal"),
    ),
    DeyeStationSensorDescription(
        key="grid_import_total",
        name="Tổng điện mua lưới",
        native_unit_of_measurement=_KWH,
        device_class=_ENERGY,
        state_class=_TOTAL,
        value_fn=lambda s: _first_float(s.operating, "buyUploadTotal", "buyTotal"),
    ),
    DeyeStationSensorDescription(
        key="grid_export_total",
        name="Tổng điện bán lưới",
        native_unit_of_measurement=_KWH,
        device_class=_ENERGY,
        state_class=_TOTAL,
        value_fn=lambda s: _first_float(s.operating, "gridUploadTotal", "gridTotal"),
    ),
    DeyeStationSensorDescription(
        key="battery_charge_total",
        name="Tổng điện sạc pin",
        native_unit_of_measurement=_KWH,
        device_class=_ENERGY,
        state_class=_TOTAL,
        value_fn=lambda s: _first_float(
            s.operating, "chargeUploadTotal", "chargeTotal"
        ),
    ),
    DeyeStationSensorDescription(
        key="battery_discharge_total",
        name="Tổng điện xả pin",
        native_unit_of_measurement=_KWH,
        device_class=_ENERGY,
        state_class=_TOTAL,
        value_fn=lambda s: _first_float(
            s.operating, "dischargeUploadTotal", "dischargeTotal"
        ),
    ),

    # Điện năng tháng / năm (mặc định tắt để nhẹ DB)
    DeyeStationSensorDescription(
        key="pv_energy_month",
        name="Sản lượng PV tháng này",
        native_unit_of_measurement=_KWH,
        device_class=_ENERGY,
        state_class=_TOTAL,
        value_fn=lambda s: _to_float(s.operating.get("generationMonth")),
        **_OFF,
    ),
    DeyeStationSensorDescription(
        key="pv_energy_year",
        name="Sản lượng PV năm nay",
        native_unit_of_measurement=_KWH,
        device_class=_ENERGY,
        state_class=_TOTAL,
        value_fn=lambda s: _to_float(s.operating.get("generationYear")),
        **_OFF,
    ),
    DeyeStationSensorDescription(
        key="load_energy_month",
        name="Tiêu thụ tải tháng này",
        native_unit_of_measurement=_KWH,
        device_class=_ENERGY,
        state_class=_TOTAL,
        value_fn=lambda s: _to_float(s.operating.get("useMonth")),
        **_OFF,
    ),
    DeyeStationSensorDescription(
        key="grid_import_month",
        name="Điện mua lưới tháng này",
        native_unit_of_measurement=_KWH,
        device_class=_ENERGY,
        state_class=_TOTAL,
        value_fn=lambda s: _to_float(s.operating.get("buyMonth")),
        **_OFF,
    ),

    # Tỷ lệ & trạng thái trạm
    DeyeStationSensorDescription(
        key="self_use_ratio",
        name="Tỷ lệ PV cấp thẳng tải",
        native_unit_of_measurement=PERCENTAGE,
        state_class=_MEAS,
        icon="mdi:solar-power",
        value_fn=lambda s: _to_float(s.operating.get("generationRatio")),
        **_OFF,
    ),
    DeyeStationSensorDescription(
        key="grid_buy_ratio",
        name="Tỷ lệ mua lưới",
        native_unit_of_measurement=PERCENTAGE,
        state_class=_MEAS,
        icon="mdi:transmission-tower-import",
        value_fn=lambda s: _to_float(s.operating.get("buyRatio")),
        **_OFF,
    ),
    DeyeStationSensorDescription(
        key="full_power_hours_today",
        name="Giờ nắng tương đương hôm nay",
        native_unit_of_measurement=_H,
        state_class=_MEAS,
        icon="mdi:weather-sunny",
        value_fn=lambda s: _to_float(s.operating.get("fullPowerHoursDay")),
        **_OFF,
    ),
    DeyeStationSensorDescription(
        key="battery_status",
        name="Trạng thái pin",
        entity_category=_DIAG,
        icon="mdi:battery-sync",
        value_fn=lambda s: _to_str(s.operating.get("batteryStatus")),
    ),
    DeyeStationSensorDescription(
        key="grid_status",
        name="Trạng thái hòa lưới",
        entity_category=_DIAG,
        icon="mdi:transmission-tower",
        value_fn=lambda s: _to_str(s.operating.get("wireStatus")),
    ),
    DeyeStationSensorDescription(
        key="network_status",
        name="Trạng thái kết nối trạm",
        entity_category=_DIAG,
        icon="mdi:cloud-check",
        value_fn=lambda s: _to_str(s.operating.get("networkStatus")),
    ),
)


# ======================================================================
# 2. CẢM BIẾN CẤP BIẾN TẦN (ĐỌC TỪ originalData ~140 TRƯỜNG)
# ======================================================================

def _inv_num(
    key: str,
    name: str,
    field: str,
    unit: Any,
    dev: Any,
    state: Any,
    **kw: Any,
) -> DeyeInverterSensorDescription:
    return DeyeInverterSensorDescription(
        key=key,
        name=name,
        native_unit_of_measurement=unit,
        device_class=dev,
        state_class=state,
        value_fn=lambda d, _m, f=field: _to_float(d.get(f)),
        **kw,
    )


def _inv_num_any(
    key: str,
    name: str,
    fields: tuple[str, ...],
    unit: Any,
    dev: Any,
    state: Any,
    **kw: Any,
) -> DeyeInverterSensorDescription:
    return DeyeInverterSensorDescription(
        key=key,
        name=name,
        native_unit_of_measurement=unit,
        device_class=dev,
        state_class=state,
        value_fn=lambda d, _m, fs=fields: _first_float(d, *fs),
        **kw,
    )


INVERTER_SENSORS: tuple[DeyeInverterSensorDescription, ...] = (
    # ---------- PV / DC ----------
    _inv_num_any("pv_power", "Tổng công suất PV", ("S_P_T", "DPi_t1"), _W, _POWER, _MEAS),
    _inv_num("pv1_power", "Công suất PV1", "DP1", _W, _POWER, _MEAS),
    _inv_num("pv1_voltage", "Điện áp PV1", "DV1", _V, _VOLTAGE, _MEAS),
    _inv_num("pv1_current", "Dòng điện PV1", "DC1", _A, _CURRENT, _MEAS),
    _inv_num("pv2_power", "Công suất PV2", "DP2", _W, _POWER, _MEAS),
    _inv_num("pv2_voltage", "Điện áp PV2", "DV2", _V, _VOLTAGE, _MEAS),
    _inv_num("pv2_current", "Dòng điện PV2", "DC2", _A, _CURRENT, _MEAS),
    _inv_num("pv3_power", "Công suất PV3", "DP3", _W, _POWER, _MEAS, **_OFF),
    _inv_num("pv3_voltage", "Điện áp PV3", "DV3", _V, _VOLTAGE, _MEAS, **_OFF),
    _inv_num("pv3_current", "Dòng điện PV3", "DC3", _A, _CURRENT, _MEAS, **_OFF),
    _inv_num("pv4_power", "Công suất PV4", "DP4", _W, _POWER, _MEAS, **_OFF),
    _inv_num("pv4_voltage", "Điện áp PV4", "DV4", _V, _VOLTAGE, _MEAS, **_OFF),
    _inv_num("pv4_current", "Dòng điện PV4", "DC4", _A, _CURRENT, _MEAS, **_OFF),
    _inv_num_any("pv_energy_today", "Sản lượng PV hôm nay", ("Etdy_ge1", "PV_D_P_G"), _KWH, _ENERGY, _TOTAL),
    _inv_num_any("pv_energy_total", "Tổng sản lượng PV", ("Et_ge0", "PV_C_P_G_A"), _KWH, _ENERGY, _TOTAL),

    # ---------- AC đầu ra biến tần (3 pha) ----------
    _inv_num("inverter_power", "Công suất phát AC tổng", "INV_O_P_T", _W, _POWER, _MEAS),
    _inv_num("inverter_power_l1", "Công suất phát AC pha L1", "INV_O_P_L1", _W, _POWER, _MEAS, **_OFF),
    _inv_num("inverter_power_l2", "Công suất phát AC pha L2", "INV_O_P_L2", _W, _POWER, _MEAS, **_OFF),
    _inv_num("inverter_power_l3", "Công suất phát AC pha L3", "INV_O_P_L3", _W, _POWER, _MEAS, **_OFF),
    _inv_num("ac_voltage_l1", "Điện áp AC pha L1", "AV1", _V, _VOLTAGE, _MEAS, **_OFF),
    _inv_num("ac_voltage_l2", "Điện áp AC pha L2", "AV2", _V, _VOLTAGE, _MEAS, **_OFF),
    _inv_num("ac_voltage_l3", "Điện áp AC pha L3", "AV3", _V, _VOLTAGE, _MEAS, **_OFF),
    _inv_num("ac_current_l1", "Dòng điện AC pha L1", "AC1", _A, _CURRENT, _MEAS, **_OFF),
    _inv_num("ac_current_l2", "Dòng điện AC pha L2", "AC2", _A, _CURRENT, _MEAS, **_OFF),
    _inv_num("ac_current_l3", "Dòng điện AC pha L3", "AC3", _A, _CURRENT, _MEAS, **_OFF),
    _inv_num("ac_frequency", "Tần số đầu ra AC", "A_Fo1", _HZ, _FREQ, _MEAS, **_OFF),
    _inv_num("output_apparent_power", "Công suất biểu kiến đầu ra", "O_P", _KVA, _APPARENT, _MEAS, **_OFF),

    # ---------- Lưới điện & CT ngoài (3 pha) ----------
    _inv_num("grid_power", "Công suất lưới tổng", "PG_Pt1", _W, _POWER, _MEAS),
    _inv_num("grid_power_l1", "Công suất lưới pha L1", "G_P_L1", _W, _POWER, _MEAS, **_OFF),
    _inv_num("grid_power_l2", "Công suất lưới pha L2", "G_P_L2", _W, _POWER, _MEAS, **_OFF),
    _inv_num("grid_power_l3", "Công suất lưới pha L3", "G_P_L3", _W, _POWER, _MEAS, **_OFF),
    _inv_num("grid_voltage_l1", "Điện áp lưới pha L1", "G_V_L1", _V, _VOLTAGE, _MEAS),
    _inv_num("grid_voltage_l2", "Điện áp lưới pha L2", "G_V_L2", _V, _VOLTAGE, _MEAS),
    _inv_num("grid_voltage_l3", "Điện áp lưới pha L3", "G_V_L3", _V, _VOLTAGE, _MEAS),
    _inv_num("grid_current_l1", "Dòng điện lưới pha L1", "G_C_L1", _A, _CURRENT, _MEAS, **_OFF),
    _inv_num("grid_current_l2", "Dòng điện lưới pha L2", "G_C_L2", _A, _CURRENT, _MEAS, **_OFF),
    _inv_num("grid_current_l3", "Dòng điện lưới pha L3", "G_C_L3", _A, _CURRENT, _MEAS, **_OFF),
    _inv_num("grid_frequency", "Tần số lưới", "PG_F1", _HZ, _FREQ, _MEAS),
    _inv_num("external_ct_power", "Công suất CT ngoài tổng", "CT_T_E", _W, _POWER, _MEAS, **_OFF),
    _inv_num("external_ct1_power", "Công suất CT ngoài pha L1", "CT1_P_E", _W, _POWER, _MEAS, **_OFF),
    _inv_num("external_ct2_power", "Công suất CT ngoài pha L2", "CT2_P_E", _W, _POWER, _MEAS, **_OFF),
    _inv_num("external_ct3_power", "Công suất CT ngoài pha L3", "CT3_P_E", _W, _POWER, _MEAS, **_OFF),
    _inv_num("internal_grid_power", "Công suất lưới nội bộ", "GS_T", _W, _POWER, _MEAS, **_OFF),
    _inv_num("grid_reactive_power", "Công suất phản kháng lưới", "G16", _VAR, _REACTIVE, _MEAS, **_OFF),
    _inv_num_any("grid_import_today", "Điện mua lưới hôm nay", ("Etdy_pu1", "E_B_D"), _KWH, _ENERGY, _TOTAL),
    _inv_num_any("grid_import_total", "Tổng điện mua lưới", ("Et_pu1", "E_B_TO"), _KWH, _ENERGY, _TOTAL),
    _inv_num_any("grid_export_today", "Điện bán lưới hôm nay", ("t_gc_tdy1", "E_S_D"), _KWH, _ENERGY, _TOTAL),
    _inv_num_any("grid_export_total", "Tổng điện bán lưới", ("t_gc1", "E_S_TO"), _KWH, _ENERGY, _TOTAL),

    # ---------- Tải tiêu thụ & UPS (3 pha) ----------
    _inv_num("load_power", "Công suất tải tổng", "E_Puse_t1", _W, _POWER, _MEAS),
    _inv_num("home_load_power", "Công suất tải thường", "HOMELOAD", _W, _POWER, _MEAS),
    _inv_num("ups_load_power", "Công suất tải UPS", "UPS_P", _W, _POWER, _MEAS),
    _inv_num("smart_load_power", "Công suất tải thông minh", "SL_P", _W, _POWER, _MEAS, **_OFF),
    _inv_num("load_power_l1", "Công suất tải pha L1", "LPP_A", _W, _POWER, _MEAS),
    _inv_num("load_power_l2", "Công suất tải pha L2", "LPP_B", _W, _POWER, _MEAS),
    _inv_num("load_power_l3", "Công suất tải pha L3", "LPP_C", _W, _POWER, _MEAS),
    _inv_num("ups_power_l1", "Công suất UPS pha L1", "C_P_L1", _W, _POWER, _MEAS, **_OFF),
    _inv_num("ups_power_l2", "Công suất UPS pha L2", "C_P_L2", _W, _POWER, _MEAS, **_OFF),
    _inv_num("ups_power_l3", "Công suất UPS pha L3", "C_P_L3", _W, _POWER, _MEAS, **_OFF),
    _inv_num("load_voltage_l1", "Điện áp tải pha L1", "C_V_L1", _V, _VOLTAGE, _MEAS, **_OFF),
    _inv_num("load_voltage_l2", "Điện áp tải pha L2", "C_V_L2", _V, _VOLTAGE, _MEAS, **_OFF),
    _inv_num("load_voltage_l3", "Điện áp tải pha L3", "C_V_L3", _V, _VOLTAGE, _MEAS, **_OFF),
    _inv_num("load_frequency", "Tần số tải", "L_F", _HZ, _FREQ, _MEAS, **_OFF),
    _inv_num("load_apparent_power", "Công suất biểu kiến tải", "E_Suse_t1", _VA, _APPARENT, _MEAS, **_OFF),
    _inv_num("load_energy_today", "Tiêu thụ tải hôm nay", "Etdy_use1", _KWH, _ENERGY, _TOTAL),
    _inv_num_any("load_energy_total", "Tổng tiêu thụ tải", ("Et_use1", "E_C_T"), _KWH, _ENERGY, _TOTAL),

    # ---------- Pin & BMS ----------
    _inv_num("battery_soc", "Dung lượng pin (SOC)", "B_left_cap1", PERCENTAGE, _BATTERY, _MEAS),
    _inv_num("battery_voltage", "Điện áp pin", "B_V1", _V, _VOLTAGE, _MEAS),
    _inv_num_any("battery_current", "Dòng điện pin", ("B_CT", "BATC1"), _A, _CURRENT, _MEAS),
    _inv_num("battery_power", "Công suất pin", "B_P1", _W, _POWER, _MEAS),
    DeyeInverterSensorDescription(
        key="battery_charge_power",
        name="Công suất sạc pin",
        native_unit_of_measurement=_W,
        device_class=_POWER,
        state_class=_MEAS,
        value_fn=lambda d, _m: _charge_power(d.get("B_P1")),
    ),
    DeyeInverterSensorDescription(
        key="battery_discharge_power",
        name="Công suất xả pin",
        native_unit_of_measurement=_W,
        device_class=_POWER,
        state_class=_MEAS,
        value_fn=lambda d, _m: _discharge_power(d.get("B_P1")),
    ),
    _inv_num("battery_temp", "Nhiệt độ pin", "B_T1", _C, _TEMP, _MEAS),
    _inv_num("battery_charge_today", "Điện sạc pin hôm nay", "Etdy_cg1", _KWH, _ENERGY, _TOTAL),
    _inv_num("battery_discharge_today", "Điện xả pin hôm nay", "Etdy_dcg1", _KWH, _ENERGY, _TOTAL),
    _inv_num("battery_charge_total", "Tổng điện sạc pin", "t_cg_n1", _KWH, _ENERGY, _TOTAL),
    _inv_num("battery_discharge_total", "Tổng điện xả pin", "t_dcg_n1", _KWH, _ENERGY, _TOTAL),
    _inv_num("battery_rated_capacity", "Dung lượng pin cấu hình", "BRC", "Ah", None, None, entity_category=_DIAG, **_OFF),
    _inv_num("bms_soc", "SOC báo từ BMS", "BMS_SOC", PERCENTAGE, _BATTERY, _MEAS, entity_category=_DIAG, **_OFF),
    _inv_num("bms_voltage", "Điện áp BMS", "BMS_B_V1", _V, _VOLTAGE, _MEAS, entity_category=_DIAG, **_OFF),
    _inv_num("bms_current", "Dòng điện BMS", "BMS_B_C1", _A, _CURRENT, _MEAS, entity_category=_DIAG, **_OFF),
    _inv_num("bms_temp", "Nhiệt độ BMS", "BMST", _C, _TEMP, _MEAS, entity_category=_DIAG, **_OFF),
    _inv_num("bms_charge_voltage", "Điện áp sạc BMS yêu cầu", "BMS_C_V", _V, _VOLTAGE, _MEAS, entity_category=_DIAG, **_OFF),
    _inv_num("bms_charge_current_limit", "Giới hạn dòng sạc BMS", "BMS_C_C_L", _A, _CURRENT, _MEAS, entity_category=_DIAG, **_OFF),
    _inv_num("bms_discharge_current_limit", "Giới hạn dòng xả BMS", "BMS_D_C_L", _A, _CURRENT, _MEAS, entity_category=_DIAG, **_OFF),

    # ---------- Máy phát điện (mặc định tắt) ----------
    _inv_num("gen_power", "Công suất máy phát", "GEN_P_T", _W, _POWER, _MEAS, **_OFF),
    _inv_num("gen_energy_today", "Điện máy phát hôm nay", "GEN_P_D", _KWH, _ENERGY, _TOTAL, **_OFF),
    _inv_num("gen_energy_total", "Tổng điện máy phát", "GEN_P_TO", _KWH, _ENERGY, _TOTAL, **_OFF),

    # ---------- Nhiệt độ & chẩn đoán biến tần ----------
    _inv_num("ac_temp", "Nhiệt độ AC biến tần", "AC_T", _C, _TEMP, _MEAS),
    _inv_num("dc_temp", "Nhiệt độ DC biến tần", "T_DC", _C, _TEMP, _MEAS),
    _inv_num("rated_power", "Công suất định mức", "Pr1", _W, _POWER, None, entity_category=_DIAG, **_OFF),
    DeyeInverterSensorDescription(
        key="battery_status",
        name="Trạng thái pin",
        entity_category=_DIAG,
        icon="mdi:battery-sync",
        value_fn=lambda d, _m: _mapped_str(d.get("B_ST1"), _BATTERY_STATUS_MAP),
    ),
    DeyeInverterSensorDescription(
        key="grid_status",
        name="Trạng thái lưới",
        entity_category=_DIAG,
        icon="mdi:transmission-tower",
        value_fn=lambda d, _m: _mapped_str(d.get("ST_PG1"), _GRID_STATUS_MAP),
        **_OFF,
    ),
    DeyeInverterSensorDescription(
        key="grid_relay_status",
        name="Trạng thái rơ-le lưới",
        entity_category=_DIAG,
        icon="mdi:electric-switch",
        value_fn=lambda d, _m: _mapped_str(d.get("GRID_RELAY_ST1"), _RELAY_STATUS_MAP),
        **_OFF,
    ),
    DeyeInverterSensorDescription(
        key="parallel_role",
        name="Vai trò song song",
        entity_category=_DIAG,
        icon="mdi:lan",
        value_fn=lambda d, m: _to_str(d.get("P_INF")) or _to_str(m.get("parallel_role")),
    ),
    DeyeInverterSensorDescription(
        key="firmware_main",
        name="Firmware MAIN",
        entity_category=_DIAG,
        value_fn=lambda d, m: _to_str(d.get("MAIN")) or _to_str(m.get("firmware_main")),
        **_OFF,
    ),
    DeyeInverterSensorDescription(
        key="firmware_hmi",
        name="Firmware HMI",
        entity_category=_DIAG,
        value_fn=lambda d, m: _to_str(d.get("HMI")) or _to_str(m.get("firmware_hmi")),
        **_OFF,
    ),
    DeyeInverterSensorDescription(
        key="logger_sn",
        name="Serial bộ thu dữ liệu",
        entity_category=_DIAG,
        icon="mdi:wifi",
        value_fn=lambda d, m: _to_str(d.get("za")) or _to_str(m.get("gateway_sn")),
        **_OFF,
    ),
    DeyeInverterSensorDescription(
        key="system_time",
        name="Giờ hệ thống biến tần",
        entity_category=_DIAG,
        icon="mdi:clock-outline",
        value_fn=lambda d, _m: _to_str(d.get("SYSTIM1")),
        **_OFF,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Thiết lập cảm biến trạm và cảm biến từng biến tần cho mỗi subentry trạm."""
    coordinators: dict[str, DeyeStationCoordinator] = hass.data[DOMAIN][entry.entry_id]
    for subentry_id, coordinator in coordinators.items():
        entities: list[SensorEntity] = [
            DeyeStationSensor(coordinator, desc) for desc in STATION_SENSORS
        ]
        snapshot = coordinator.data
        inverters_meta = snapshot.inverters_meta if snapshot else coordinator.inverters_meta
        for dev_id in inverters_meta:
            for desc in INVERTER_SENSORS:
                entities.append(DeyeInverterSensor(coordinator, dev_id, desc))
        async_add_entities(entities, config_subentry_id=subentry_id)


class DeyeStationSensor(CoordinatorEntity[DeyeStationCoordinator], SensorEntity):
    """Cảm biến tổng hợp cấp trạm DeyeCloud."""

    _attr_has_entity_name = True
    _unrecorded_attributes = frozenset({"chu_so_huu", "tai_khoan_deye", "ma_tram", "ten_tram"})
    entity_description: DeyeStationSensorDescription

    def __init__(
        self,
        coordinator: DeyeStationCoordinator,
        description: DeyeStationSensorDescription,
    ) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        self._attr_unique_id = f"station_{coordinator.station_id}_{description.key}"
        self._attr_device_info = station_device_info(
            coordinator.station_id,
            coordinator.station_name,
            coordinator.account_email,
        )

    @property
    def native_value(self) -> Any:
        snapshot = self.coordinator.data
        if snapshot is None:
            return None
        return self.entity_description.value_fn(snapshot)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        attrs: dict[str, Any] = {
            "ma_tram": str(self.coordinator.station_id),
            "ten_tram": self.coordinator.station_name,
        }
        if self.coordinator.account_email:
            attrs["chu_so_huu"] = self.coordinator.account_email
            attrs["tai_khoan_deye"] = self.coordinator.account_email
        return attrs


class DeyeInverterSensor(CoordinatorEntity[DeyeStationCoordinator], SensorEntity):
    """Cảm biến đọc từ originalData của 1 biến tần Deye."""

    _attr_has_entity_name = True
    _unrecorded_attributes = frozenset({"chu_so_huu", "tai_khoan_deye", "ma_tram", "ten_tram", "ma_may"})
    entity_description: DeyeInverterSensorDescription

    def __init__(
        self,
        coordinator: DeyeStationCoordinator,
        device_id: int,
        description: DeyeInverterSensorDescription,
    ) -> None:
        super().__init__(coordinator)
        self._device_id = int(device_id)
        self.entity_description = description
        self._attr_unique_id = f"inverter_{self._device_id}_{description.key}"

        snapshot = coordinator.data
        meta = (
            (snapshot.inverters_meta.get(self._device_id) if snapshot else None)
            or coordinator.inverters_meta.get(self._device_id)
            or {"device_id": self._device_id}
        )
        raw = snapshot.inverters_data.get(self._device_id) if snapshot else {}
        self._device_sn = _to_str(meta.get("device_sn")) or _to_str(raw.get("SN1")) or str(self._device_id)
        self._attr_device_info = inverter_device_info(
            coordinator.station_id,
            coordinator.station_name,
            meta,
            raw,
            coordinator.account_email,
            via_device_id=coordinator.station_device_id,
        )

    @property
    def available(self) -> bool:
        snapshot = self.coordinator.data
        return (
            super().available
            and snapshot is not None
            and self._device_id in snapshot.inverters_data
        )

    @property
    def native_value(self) -> Any:
        snapshot = self.coordinator.data
        if snapshot is None:
            return None
        raw = snapshot.inverters_data.get(self._device_id)
        if not raw:
            return None
        meta = snapshot.inverters_meta.get(self._device_id) or {}
        return self.entity_description.value_fn(raw, meta)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        attrs: dict[str, Any] = {
            "ma_may": self._device_sn,
            "ma_tram": str(self.coordinator.station_id),
            "ten_tram": self.coordinator.station_name,
        }
        if self.coordinator.account_email:
            attrs["chu_so_huu"] = self.coordinator.account_email
            attrs["tai_khoan_deye"] = self.coordinator.account_email
        return attrs
