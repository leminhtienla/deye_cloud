"""Bộ kiểm thử đơn vị không phụ thuộc dữ liệu thật (an toàn đưa lên GitHub)."""
from __future__ import annotations

import asyncio
from datetime import date
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import types
import unittest

# Thêm đường dẫn gốc repo để import custom_components.deye_cloud
REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


def _install_ha_stubs() -> None:
    """Cài stub gọn cho homeassistant khi chạy unit test không cài full HA core."""
    if "homeassistant" in sys.modules:
        return

    def mod(name: str) -> types.ModuleType:
        m = types.ModuleType(name)
        sys.modules[name] = m
        return m

    ha = mod("homeassistant")
    mod("homeassistant.config_entries")
    mod("homeassistant.const")
    mod("homeassistant.core")
    mod("homeassistant.data_entry_flow")
    mod("homeassistant.exceptions")
    mod("homeassistant.helpers")
    mod("homeassistant.helpers.aiohttp_client")
    mod("homeassistant.helpers.config_validation")
    mod("homeassistant.helpers.device_registry")
    mod("homeassistant.helpers.entity_platform")
    mod("homeassistant.helpers.selector")
    mod("homeassistant.helpers.typing")
    mod("homeassistant.helpers.update_coordinator")
    mod("homeassistant.components")
    mod("homeassistant.components.sensor")
    mod("homeassistant.components.button")
    mod("homeassistant.components.number")
    mod("homeassistant.components.select")
    mod("homeassistant.components.switch")
    mod("homeassistant.components.text")
    mod("homeassistant.util")
    mod("homeassistant.util.dt")

    # Constants
    c = sys.modules["homeassistant.const"]
    c.PERCENTAGE = "%"
    c.EntityCategory = types.SimpleNamespace(CONFIG="config", DIAGNOSTIC="diagnostic")
    c.Platform = types.SimpleNamespace(
        BUTTON="button", NUMBER="number", SELECT="select",
        SENSOR="sensor", SWITCH="switch", TEXT="text",
    )
    c.UnitOfPower = types.SimpleNamespace(WATT="W", KILO_WATT="kW")
    c.UnitOfEnergy = types.SimpleNamespace(KILO_WATT_HOUR="kWh")
    c.UnitOfElectricPotential = types.SimpleNamespace(VOLT="V")
    c.UnitOfElectricCurrent = types.SimpleNamespace(AMPERE="A")
    c.UnitOfFrequency = types.SimpleNamespace(HERTZ="Hz")
    c.UnitOfTemperature = types.SimpleNamespace(CELSIUS="°C")
    c.UnitOfApparentPower = types.SimpleNamespace(VOLT_AMPERE="VA", KILO_VOLT_AMPERE="kVA")
    c.UnitOfReactivePower = types.SimpleNamespace(VOLT_AMPERE_REACTIVE="var")
    c.UnitOfTime = types.SimpleNamespace(HOURS="h")

    # Exceptions
    ex = sys.modules["homeassistant.exceptions"]
    class HomeAssistantError(Exception):
        pass
    class ConfigEntryAuthFailed(HomeAssistantError):
        pass
    class ConfigEntryNotReady(HomeAssistantError):
        pass
    class ServiceValidationError(HomeAssistantError):
        pass
    ex.HomeAssistantError = HomeAssistantError
    ex.ConfigEntryAuthFailed = ConfigEntryAuthFailed
    ex.ConfigEntryNotReady = ConfigEntryNotReady
    ex.ServiceValidationError = ServiceValidationError

    # Sensor
    from dataclasses import dataclass
    s = sys.modules["homeassistant.components.sensor"]
    @dataclass(frozen=True, kw_only=True)
    class SensorEntityDescription:
        key: str
        name: str | None = None
        native_unit_of_measurement: str | None = None
        device_class: str | None = None
        state_class: str | None = None
        entity_category: str | None = None
        icon: str | None = None
        entity_registry_enabled_default: bool = True
    s.SensorEntityDescription = SensorEntityDescription
    s.SensorEntity = type("SensorEntity", (), {})
    s.SensorDeviceClass = types.SimpleNamespace(
        POWER="power", ENERGY="energy", VOLTAGE="voltage", CURRENT="current",
        FREQUENCY="frequency", TEMPERATURE="temperature", BATTERY="battery",
        APPARENT_POWER="apparent_power", REACTIVE_POWER="reactive_power",
    )
    s.SensorStateClass = types.SimpleNamespace(
        MEASUREMENT="measurement", TOTAL_INCREASING="total_increasing",
    )

    # DeviceInfo / Coordinator / ConfigEntry
    class DeviceInfo(dict):
        def __init__(self, **kw):
            super().__init__(**kw)
    sys.modules["homeassistant.helpers.device_registry"].DeviceInfo = DeviceInfo
    sys.modules["homeassistant.helpers.device_registry"].async_get = lambda h: None

    class DataUpdateCoordinator:
        def __class_getitem__(cls, item):
            return cls
        def __init__(self, hass, logger, *, name="", update_interval=None, config_entry=None):
            self.hass = hass
            self.logger = logger
            self.name = name
            self.update_interval = update_interval
            self.config_entry = config_entry
            self.data = None
        def async_set_updated_data(self, data):
            self.data = data
        async def async_refresh(self):
            self.data = await self._async_update_data()
        async def async_request_refresh(self):
            await self.async_refresh()

    class CoordinatorEntity:
        def __class_getitem__(cls, item):
            return cls
        def __init__(self, coordinator):
            self.coordinator = coordinator
        @property
        def available(self):
            return True
        async def async_added_to_hass(self):
            pass

    class UpdateFailed(Exception):
        pass

    uc = sys.modules["homeassistant.helpers.update_coordinator"]
    uc.DataUpdateCoordinator = DataUpdateCoordinator
    uc.CoordinatorEntity = CoordinatorEntity
    uc.UpdateFailed = UpdateFailed

    ce = sys.modules["homeassistant.config_entries"]
    ce.ConfigEntry = type("ConfigEntry", (), {})
    ce.ConfigSubentryData = dict
    ce.ConfigFlow = type("ConfigFlow", (), {"__init_subclass__": classmethod(lambda cls, **kw: None)})
    ce.OptionsFlow = type("OptionsFlow", (), {})
    ce.ConfigSubentryFlow = type("ConfigSubentryFlow", (), {})
    ce.SOURCE_REAUTH = "reauth"

    core = sys.modules["homeassistant.core"]
    core.HomeAssistant = type("HomeAssistant", (), {})
    core.ServiceCall = type("ServiceCall", (), {})
    core.ServiceResponse = dict
    core.SupportsResponse = types.SimpleNamespace(OPTIONAL="optional")
    core.callback = lambda fn: fn

    sys.modules["homeassistant.helpers.entity_platform"].AddConfigEntryEntitiesCallback = object
    sys.modules["homeassistant.helpers.aiohttp_client"].async_get_clientsession = lambda h: None
    sys.modules["homeassistant.helpers.config_validation"].config_entry_only_config_schema = lambda d: None
    sys.modules["homeassistant.helpers.typing"].ConfigType = dict
    sys.modules["homeassistant.components.button"].ButtonEntity = type("ButtonEntity", (), {})
    sys.modules["homeassistant.components.number"].NumberEntity = type("NumberEntity", (), {})
    sys.modules["homeassistant.components.number"].NumberMode = types.SimpleNamespace(BOX="box")
    sys.modules["homeassistant.components.select"].SelectEntity = type("SelectEntity", (), {})
    sys.modules["homeassistant.components.switch"].SwitchEntity = type("SwitchEntity", (), {})
    sys.modules["homeassistant.components.text"].TextEntity = type("TextEntity", (), {})
    sys.modules["homeassistant.helpers.config_validation"].string = str
    sys.modules["homeassistant.helpers.config_validation"].date = object
    sys.modules["homeassistant.helpers.config_validation"].boolean = bool

    try:
        import voluptuous  # noqa: F401
    except ImportError:
        vol = mod("voluptuous")
        vol.Schema = lambda s: s
        vol.Required = lambda k, **kw: k
        vol.Optional = lambda k, **kw: k
        vol.All = lambda *a: a
        vol.Coerce = lambda t: t
        vol.Range = lambda **kw: None

    try:
        import aiohttp  # noqa: F401
    except ImportError:
        aio = mod("aiohttp")
        class ClientError(Exception):
            pass
        class ClientTimeout:
            def __init__(self, total=None):
                self.total = total
        aio.ClientError = ClientError
        aio.ClientTimeout = ClientTimeout
        aio.ClientSession = object


_install_ha_stubs()

from custom_components.deye_cloud.api import DeyeCloudApi, DeyeCloudAuthError, hash_password
from custom_components.deye_cloud.const import (
    BATTERY_WRITE_KEYS,
    CODE_READ_BATTERY,
    CODE_READ_TOU,
    CODE_WRITE_BATTERY,
    CODE_WRITE_TOU,
    GROUP_BATTERY,
    GROUP_TOU,
    TOU_WRITE_KEYS,
)
from custom_components.deye_cloud.coordinator import StationSnapshot
from custom_components.deye_cloud.history import (
    build_inverter_columns,
    parse_inverter_day,
    parse_station_day,
    write_export_files,
)
from custom_components.deye_cloud.sensor import (
    INVERTER_SENSORS,
    STATION_SENSORS,
    format_inverter_device_name,
)
from custom_components.deye_cloud.settings import (
    DeyeSettingsCoordinator,
    format_tou_time,
    normalize_tou_time,
)


class _FakeResp:
    def __init__(self, status: int, body: object) -> None:
        self.status = status
        self._text = body if isinstance(body, str) else json.dumps(body)

    async def text(self) -> str:
        return self._text

    async def __aenter__(self) -> "_FakeResp":
        return self

    async def __aexit__(self, *args: object) -> None:
        return None


class _FakeSession:
    """Giả lập aiohttp.ClientSession ghi lại toàn bộ yêu cầu HTTP."""

    def __init__(self, handler) -> None:
        self.handler = handler
        self.calls: list[dict] = []

    def post(self, url: str, **kwargs):
        return self.request("POST", url, **kwargs)

    def get(self, url: str, **kwargs):
        return self.request("GET", url, **kwargs)

    def request(self, method: str, url: str, **kwargs):
        self.calls.append({"method": method, "url": url, **kwargs})
        status, body = self.handler(method, url, kwargs)
        return _FakeResp(status, body)


class TestDeyeCloudUnit(unittest.TestCase):
    """Kiểm thử OAuth, cảm biến, xuất lịch sử và cài đặt TOU/Pin."""

    def test_hash_password_sha256_lowercase(self) -> None:
        expected = hashlib.sha256(b"Secret123!").hexdigest()
        self.assertEqual(hash_password("Secret123!"), expected)
        self.assertEqual(len(expected), 64)

    def test_tou_time_helpers(self) -> None:
        self.assertEqual(normalize_tou_time("17:30"), "1730")
        self.assertEqual(normalize_tou_time("0000"), "0000")
        self.assertEqual(format_tou_time("0830"), "08:30")
        with self.assertRaises(ValueError):
            normalize_tou_time("25:00")
        with self.assertRaises(ValueError):
            normalize_tou_time("abc")

    def test_unique_sensor_keys(self) -> None:
        st_keys = [d.key for d in STATION_SENSORS]
        inv_keys = [d.key for d in INVERTER_SENSORS]
        self.assertEqual(len(st_keys), len(set(st_keys)), "Trùng key ở STATION_SENSORS")
        self.assertEqual(len(inv_keys), len(set(inv_keys)), "Trùng key ở INVERTER_SENSORS")

    def test_oauth_two_step_and_refresh_on_401(self) -> None:
        state = {"expired_once": False}

        def handler(method, url, kwargs):
            if url.endswith("/oauth-s/oauth/token"):
                data = kwargs["data"]
                gt = data["grant_type"]
                if gt == "password":
                    assert data["password"] == hash_password("demo_pw")
                    assert data["identity_type"] == "2"
                    assert data["client_id"] == "test"
                    return 200, {
                        "access_token": "uc_tok_1",
                        "refresh_token": "uc_ref_1",
                        "expires_in": 5183999,
                        "mdc": "uc",
                    }
                if gt == "switch_org":
                    assert data["access_token"] == "uc_tok_1"
                    assert data["data_center"] == "eu"
                    return 200, {
                        "access_token": "eu_tok_1",
                        "refresh_token": "eu_ref_1",
                        "expires_in": 5183999,
                        "mdc": "eu",
                    }
                if gt == "refresh_token":
                    assert data["refresh_token"] == "eu_ref_1"
                    return 200, {
                        "access_token": "eu_tok_2",
                        "refresh_token": "eu_ref_2",
                        "expires_in": 5183999,
                        "mdc": "eu",
                    }
            if url.endswith("/uc-s/data-center/last-select-center"):
                assert kwargs["headers"]["Authorization"] == "Bearer uc_tok_1"
                return 200, "eu"
            if "/maintain-s/operating/system/100001" in url:
                auth = kwargs["headers"]["Authorization"]
                if auth == "Bearer eu_tok_1" and not state["expired_once"]:
                    state["expired_once"] = True
                    return 401, {"error": "invalid_token"}
                assert auth == "Bearer eu_tok_2"
                return 200, {"generationPower": 12000.0, "batteryPower": -5000.0}
            raise AssertionError(f"Unexpected call {method} {url}")

        async def run():
            sess = _FakeSession(handler)
            api = DeyeCloudApi(sess, "user@example.com", "demo_pw")
            await api.async_login()
            self.assertEqual(api.data_center, "eu")
            self.assertEqual(api.access_token, "eu_tok_1")
            res = await api.async_get_station_operating(100001)
            self.assertEqual(res["generationPower"], 12000.0)
            self.assertEqual(api.access_token, "eu_tok_2")

        asyncio.run(run())

    def test_oauth_wrong_password_raises_auth_error(self) -> None:
        def handler(method, url, kwargs):
            return 400, {"error": "invalid_grant", "error_description": "Bad credentials"}

        async def run():
            api = DeyeCloudApi(_FakeSession(handler), "user@example.com", "wrong")
            with self.assertRaises(DeyeCloudAuthError):
                await api.async_login()

        asyncio.run(run())

    def test_sensor_sign_conventions(self) -> None:
        snap = StationSnapshot(
            station_id=100001,
            station_name="Demo",
            operating={
                "generationPower": 18500.0,
                "usePower": 4800.0,
                "wirePower": 120.0,  # mua lưới
                "batteryPower": -13500.0,  # đang sạc
                "batterySoc": 55.0,
                "batteryBv": 54.2,
                "generationValue": 45.2,
                "generationUploadTotal": 12345.6,
            },
            display={"homeLoadPower": 4600.0, "upsLoadPower": 200.0},
        )
        by_key = {d.key: d.value_fn(snap) for d in STATION_SENSORS}
        self.assertEqual(by_key["pv_power"], 18500.0)
        self.assertEqual(by_key["grid_power"], 120.0)
        self.assertEqual(by_key["grid_import_power"], 120.0)
        self.assertEqual(by_key["grid_export_power"], 0.0)
        self.assertEqual(by_key["battery_power"], -13500.0)
        self.assertEqual(by_key["battery_charge_power"], 13500.0)
        self.assertEqual(by_key["battery_discharge_power"], 0.0)
        self.assertEqual(by_key["home_load_power"], 4600.0)
        self.assertEqual(by_key["ups_load_power"], 200.0)
        self.assertEqual(by_key["pv_energy_total"], 12345.6)

        # Kiểm tra chiều xả pin & bán lưới
        snap.operating["batteryPower"] = 20800.0
        snap.operating["wirePower"] = -15.0
        by_key2 = {d.key: d.value_fn(snap) for d in STATION_SENSORS}
        self.assertEqual(by_key2["battery_charge_power"], 0.0)
        self.assertEqual(by_key2["battery_discharge_power"], 20800.0)
        self.assertEqual(by_key2["grid_import_power"], 0.0)
        self.assertEqual(by_key2["grid_export_power"], 15.0)

        self.assertEqual(
            format_inverter_device_name("Beta", {"device_sn": "2500000001", "parallel_role": "M1"}),
            "Deye Beta M1 2500000001",
        )

    def test_settings_read_before_write_battery_and_tou(self) -> None:
        sent_orders: list[dict] = []
        base_dcsz = {k: "10" for k in BATTERY_WRITE_KEYS}
        base_dcsz.update({"0062_006F": "11", "0066": "1120", "006C": "280", "0079": "24", "007A": "0", "0072": "99"})
        base_tou = {k: "0" for k in TOU_WRITE_KEYS}
        base_tou.update({
            "0092": "255", "0092-1": "1", "0075": "10",
            "0094": "0000", "0095": "0600", "0096": "0830",
            "0097": "1445", "0098": "1730", "0099": "2230",
            "009A": "5000", "009B": "12000", "009C": "15000",
            "009D": "1000", "009E": "15000", "009F": "10000",
            "00A0": "49.5", "00A1": "50", "00A2": "51",
            "00A3": "52.5", "00A4": "49.5", "00A5": "49.5",
            "00A6": "50", "00A7": "10", "00A8": "10",
            "00A9": "10", "00AA": "10", "00AB": "10",
        })

        last_order: dict = {}

        def handler(method, url, kwargs):
            if url.endswith("/oauth-s/oauth/token"):
                return 200, {"access_token": "tok", "refresh_token": "ref", "expires_in": 99999, "mdc": "eu"}
            if url.endswith("/uc-s/data-center/last-select-center"):
                return 200, "eu"
            if "/order-s/order/manager/get-device-code/" in url:
                return 200, {"batch": {"group": "G1114"}}
            if url.endswith("/order-s/order/action/control/send"):
                body = kwargs["json"]
                sent_orders.append(body)
                ts = 1798529000000 + len(sent_orders) * 5000
                code = body["code"]
                if code == CODE_READ_BATTERY:
                    ar = base_dcsz
                elif code == CODE_READ_TOU:
                    ar = base_tou
                else:
                    ip = json.loads(body["extendWeb"])["inputParam"]
                    ar = {k: 1 for k in ip}
                last_order.clear()
                last_order.update({
                    "groupCode": f"G1114,{code}",
                    "createTime": ts,
                    "status": 666,
                    "analysisResult": json.dumps(ar),
                })
                return 200, {"currentTimeMillis": ts}
            if "/order-s/order/action/last/batchParam/single" in url:
                return 200, dict(last_order)
            raise AssertionError(f"Unexpected {method} {url}")

        async def run():
            import custom_components.deye_cloud.api as api_mod
            orig_poll = api_mod.SETTING_POLL_INTERVAL
            api_mod.SETTING_POLL_INTERVAL = 0.01
            try:
                api = DeyeCloudApi(_FakeSession(handler), "u@example.com", "pw")
                coord = DeyeSettingsCoordinator(
                    None, None, api, 100001, "Demo",
                    {
                        "device_id": 200001,
                        "device_sn": "2500000001",
                        "gateway_id": 300001,
                        "gateway_sn": "D25000000001",
                        "product_id": "0_5411_1",
                    },
                )
                # 1. Ghi 1 thanh ghi pin -> phải đọc r_dcsz trước, sau đó ghi đủ 19 khóa s_dcsz
                await coord.async_write_battery({"006C": "260"})
                self.assertEqual([o["code"] for o in sent_orders], [CODE_READ_BATTERY, CODE_WRITE_BATTERY])
                ip_bat = json.loads(sent_orders[1]["extendWeb"])["inputParam"]
                self.assertEqual(set(ip_bat.keys()), set(BATTERY_WRITE_KEYS))
                self.assertEqual(ip_bat["006C"]["v"], "260")
                self.assertEqual(ip_bat["0066"]["v"], "1120")  # giữ nguyên giá trị live
                self.assertIsInstance(ip_bat["0072"]["v"], int)

                # 2. Ghi đồng bộ lịch TOU (khung 1 sạc lưới + đổi khung 4 giờ 15:00 SOC 95%)
                sent_orders.clear()
                res_tou = await coord.async_write_tou_batch(
                    enabled=True,
                    slots=[
                        {"slot": 1, "time": "00:00", "soc_pct": 60, "grid_charge": True},
                        {"slot": 4, "time": "15:00", "soc_pct": 95, "power_w": 500},
                    ],
                )
                self.assertEqual([o["code"] for o in sent_orders], [CODE_READ_TOU, CODE_WRITE_TOU])
                ip_tou = json.loads(sent_orders[1]["extendWeb"])["inputParam"]
                self.assertEqual(set(ip_tou.keys()), set(TOU_WRITE_KEYS))
                self.assertEqual(ip_tou["00A6"]["v"], "60")
                self.assertEqual(ip_tou["00AC"]["v"], "1")
                self.assertEqual(ip_tou["00AC-1"]["v"], "1")
                self.assertEqual(ip_tou["0097"]["v"], "1500")
                self.assertEqual(ip_tou["00A9"]["v"], "95")
                self.assertEqual(ip_tou["009D"]["v"], "500")
                self.assertEqual(ip_tou["0098"]["v"], "1730")  # khung 5 không bị ảnh hưởng
                self.assertEqual(res_tou["00A9"], "95")
                self.assertEqual(coord.get_register(GROUP_BATTERY, "006C"), "260")
                self.assertEqual(coord.get_register(GROUP_TOU, "00A9"), "95")
            finally:
                api_mod.SETTING_POLL_INTERVAL = orig_poll

        asyncio.run(run())

    def test_history_station_and_inverter_csv_export(self) -> None:
        station_payload = {
            "statistics": {"generationValue": 82.3, "useValue": 47.4, "buyValue": 19.8, "gridValue": 0.0, "chargeValue": 55.9, "dischargeValue": 1.2},
            "records": [
                {"dateTime": 1798477200.0, "pvPower": 0.0, "usePower": 844.0, "wirePower": 1008.0, "buyPower": 1008.0, "batteryPower": -46.0, "batterySoc": 10.0, "batteryBv": 51.65},
                {"dateTime": 1798528500.0, "pvPower": 10420.0, "usePower": 10534.0, "wirePower": 9.0, "buyPower": 9.0, "batteryPower": 137.0, "batterySoc": 100.0, "batteryBv": 55.095},
            ],
        }
        rows, summary = parse_station_day(date(2026, 12, 29), station_payload)
        self.assertEqual(len(rows), 2)
        self.assertEqual(summary["pv_kwh"], 82.3)

        inv_series = [
            {"storageName": "S_P_T", "name": "Total Solar Power", "unit": "W", "detailList": [{"collectionTime": 1798477359, "value": "0.00"}, {"collectionTime": 1798528840, "value": "5166.00"}]},
            {"storageName": "Etdy_ge1", "name": "Daily Production", "unit": "kWh", "detailList": [{"collectionTime": 1798477359, "value": "0.00"}, {"collectionTime": 1798528840, "value": "41.80"}]},
        ]
        irows, meta, isum = parse_inverter_day(date(2026, 12, 29), inv_series)
        self.assertEqual(len(irows), 2)
        self.assertEqual(isum["pv_kwh"], 41.8)
        cols = build_inverter_columns(set(meta.keys()))
        self.assertEqual(cols[:4], ["timestamp", "epoch_s", "S_P_T", "Etdy_ge1"])

        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "out.csv"
            write_export_files(p, irows, cols, {"rows": len(irows)})
            self.assertTrue(p.exists())
            self.assertTrue(p.with_suffix(".json").exists())
            self.assertIn("S_P_T", p.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
