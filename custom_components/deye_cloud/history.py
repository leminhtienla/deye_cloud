"""Chuyển đổi và ghi file lịch sử CSV + JSON cho Deye Cloud Inverter."""
from __future__ import annotations

import csv
from datetime import date, datetime, timezone
import json
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

STATION_COLUMNS: tuple[str, ...] = (
    "timestamp",
    "epoch_s",
    "pv_power_w",
    "load_power_w",
    "wire_power_w",
    "buy_power_w",
    "grid_power_w",
    "battery_power_w",
    "charge_power_w",
    "discharge_power_w",
    "battery_soc_pct",
    "battery_voltage_v",
    "generator_power_w",
    "micro_inverter_power_w",
)

# Nhóm cột ưu tiên đứng đầu khi xuất lịch sử từng biến tần (131 thông số 3 phút/điểm)
INVERTER_PRIORITY_FIELDS: tuple[str, ...] = (
    "S_P_T", "DP1", "DP2", "DV1", "DV2", "DC1", "DC2",
    "INV_O_P_T", "INV_O_P_L1", "INV_O_P_L2", "INV_O_P_L3",
    "E_Puse_t1", "LPP_A", "LPP_B", "LPP_C", "UPS_P", "C_P_L1", "C_P_L2", "C_P_L3",
    "PG_Pt1", "G_P_L1", "G_P_L2", "G_P_L3", "CT_T_E",
    "G_V_L1", "G_V_L2", "G_V_L3", "PG_F1",
    "B_left_cap1", "B_V1", "B_CT", "B_P1", "B_T1", "BMS_SOC", "BMS_B_V1", "BMS_B_C1",
    "AC_T",
    "Etdy_ge1", "Etdy_use1", "Etdy_pu1", "t_gc_tdy1", "Etdy_cg1", "Etdy_dcg1",
    "Et_ge0", "E_C_T", "E_B_TO", "E_S_TO", "t_cg_n1", "t_dcg_n1",
)


def _fmt_ts(epoch_s: float, tz_name: str) -> str:
    try:
        tz = ZoneInfo(tz_name)
    except Exception:  # noqa: BLE001
        tz = timezone.utc
    return datetime.fromtimestamp(epoch_s, tz).strftime("%Y-%m-%d %H:%M:%S")


def _num_or_blank(val: Any) -> Any:
    if val is None or val == "":
        return ""
    try:
        f = float(val)
        return int(f) if f.is_integer() else round(f, 3)
    except (TypeError, ValueError):
        return str(val)


def parse_station_day(
    day: date, payload: dict[str, Any], tz_name: str = "Asia/Ho_Chi_Minh"
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Tách chuỗi mẫu 5 phút và tổng hợp ngày từ batteryPower/{station}/stats/daily."""
    records = payload.get("records") or []
    rows: list[dict[str, Any]] = []
    for rec in records:
        if not isinstance(rec, dict) or rec.get("dateTime") is None:
            continue
        ts = float(rec["dateTime"])
        rows.append(
            {
                "timestamp": _fmt_ts(ts, tz_name),
                "epoch_s": int(ts),
                "pv_power_w": _num_or_blank(rec.get("pvPower", rec.get("generationPower"))),
                "load_power_w": _num_or_blank(rec.get("usePower")),
                "wire_power_w": _num_or_blank(rec.get("wirePower")),
                "buy_power_w": _num_or_blank(rec.get("buyPower")),
                "grid_power_w": _num_or_blank(rec.get("gridPower")),
                "battery_power_w": _num_or_blank(rec.get("batteryPower")),
                "charge_power_w": _num_or_blank(rec.get("chargePower")),
                "discharge_power_w": _num_or_blank(rec.get("dischargePower")),
                "battery_soc_pct": _num_or_blank(rec.get("batterySoc")),
                "battery_voltage_v": _num_or_blank(rec.get("batteryBv")),
                "generator_power_w": _num_or_blank(rec.get("generatorPower")),
                "micro_inverter_power_w": _num_or_blank(rec.get("microInverterPower")),
            }
        )

    stats = payload.get("statistics") if isinstance(payload.get("statistics"), dict) else {}
    summary = {
        "date": day.isoformat(),
        "samples": len(rows),
        "pv_kwh": _num_or_blank(stats.get("generationValue")),
        "load_kwh": _num_or_blank(stats.get("useValue")),
        "buy_kwh": _num_or_blank(stats.get("buyValue")),
        "sell_kwh": _num_or_blank(stats.get("gridValue")),
        "charge_kwh": _num_or_blank(stats.get("chargeValue")),
        "discharge_kwh": _num_or_blank(stats.get("dischargeValue")),
        "full_power_hours": _num_or_blank(stats.get("fullPowerHoursDay")),
    }
    return rows, summary


def parse_inverter_day(
    day: date, series_list: list[dict[str, Any]], tz_name: str = "Asia/Ho_Chi_Minh"
) -> tuple[list[dict[str, Any]], dict[str, dict[str, str]], dict[str, Any]]:
    """Xoay dữ liệu dạng danh sách chuỗi (storageName -> detailList) thành bảng theo mốc thời gian."""
    by_ts: dict[int, dict[str, Any]] = {}
    field_meta: dict[str, dict[str, str]] = {}

    for series in series_list:
        if not isinstance(series, dict):
            continue
        col = str(series.get("storageName") or "").strip()
        if not col:
            continue
        field_meta[col] = {
            "name": str(series.get("name") or col).replace("\xa0", " ").strip(),
            "unit": str(series.get("unit") or "").strip(),
        }
        for point in series.get("detailList") or []:
            if not isinstance(point, dict) or point.get("collectionTime") is None:
                continue
            ts = int(point["collectionTime"])
            row = by_ts.setdefault(
                ts,
                {"timestamp": _fmt_ts(ts, tz_name), "epoch_s": ts},
            )
            row[col] = _num_or_blank(point.get("value"))

    sorted_rows = [by_ts[ts] for ts in sorted(by_ts)]
    last_row = sorted_rows[-1] if sorted_rows else {}
    summary = {
        "date": day.isoformat(),
        "samples": len(sorted_rows),
        "pv_kwh": last_row.get("Etdy_ge1", ""),
        "load_kwh": last_row.get("Etdy_use1", ""),
        "buy_kwh": last_row.get("Etdy_pu1", ""),
        "sell_kwh": last_row.get("t_gc_tdy1", ""),
        "charge_kwh": last_row.get("Etdy_cg1", ""),
        "discharge_kwh": last_row.get("Etdy_dcg1", ""),
    }
    return sorted_rows, field_meta, summary


def build_inverter_columns(all_fields: set[str]) -> list[str]:
    """Xếp cột ưu tiên trước, các cột còn lại theo thứ tự chữ cái."""
    cols = ["timestamp", "epoch_s"]
    for key in INVERTER_PRIORITY_FIELDS:
        if key in all_fields:
            cols.append(key)
    for key in sorted(all_fields):
        if key not in cols:
            cols.append(key)
    return cols


def write_export_files(
    csv_path: Path,
    rows: list[dict[str, Any]],
    columns: list[str],
    metadata: dict[str, Any],
) -> None:
    """Ghi đồng thời file CSV (UTF-8, LF) và file JSON mô tả cột đi kèm."""
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    with csv_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(
            handle, fieldnames=columns, extrasaction="ignore", lineterminator="\n"
        )
        writer.writeheader()
        for row in rows:
            writer.writerow({col: row.get(col, "") for col in columns})

    meta_path = csv_path.with_suffix(".json")
    meta_path.write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
