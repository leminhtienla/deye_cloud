"""Client gọi API web www.deyecloud.com (DeyeCloud) cho Home Assistant.

Quy trình xác thực (đối chiếu từ app.js và HAR thực tế):
1. POST /oauth-s/oauth/token (grant_type=password, password = SHA-256 hex thường)
   -> nhận uc_token (mdc="uc")
2. GET /uc-s/data-center/last-select-center (Bearer uc_token)
   -> xác định data_center (vd: "eu", "us", "in")
3. POST /oauth-s/oauth/token (grant_type=switch_org, access_token=uc_token,
   org_id=0 hoặc id tổ chức, data_center=dc)
   -> nhận regional access_token + refresh_token (~60 ngày)
4. Khi token hết hạn (HTTP 401): thử grant_type=refresh_token trước, nếu lỗi
   thì đăng nhập lại từ đầu bằng email + mật khẩu.
"""
from __future__ import annotations

import asyncio
from datetime import date
import hashlib
import json
import logging
import time
from typing import Any

import aiohttp

from .const import (
    BASE_URL,
    DATA_CENTER_AUTO,
    DEFAULT_CODE_GROUP,
    DEFAULT_ORG_ID,
    OAUTH_CLIENT_ID,
    OP_TYPE_READ,
    OP_TYPE_WRITE,
    ORDER_STATUS_DONE,
    PLATFORM_NAME,
    SETTING_ORDER_TIMEOUT,
    SETTING_POLL_INTERVAL,
    SETTING_POLL_TIMEOUT,
    SYSTEM_NAME,
)

_LOGGER = logging.getLogger(__name__)


class DeyeCloudApiError(Exception):
    """Lỗi chung khi gọi API DeyeCloud."""


class DeyeCloudAuthError(DeyeCloudApiError):
    """Lỗi xác thực (sai tài khoản/mật khẩu hoặc token không làm mới được)."""


def hash_password(password: str) -> str:
    """Băm mật khẩu bằng SHA-256 hex chữ thường theo đúng chuẩn DeyeCloud web."""
    return hashlib.sha256(password.encode("utf-8")).hexdigest()


def _infer_identity_type(identifier: str) -> str:
    """2 = email, 1 = số điện thoại, 3 = tên đăng nhập."""
    cleaned = identifier.strip()
    if "@" in cleaned:
        return "2"
    digits = cleaned.lstrip("+").replace(" ", "").replace("-", "")
    if digits.isdigit() and len(digits) >= 8:
        return "1"
    return "3"


def _parse_json_field(raw: Any) -> dict[str, Any]:
    """Giải mã chuỗi JSON lồng nhau (featureData, analysisResult, extendWeb)."""
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                return parsed
        except ValueError:
            return {}
    return {}


class DeyeCloudApi:
    """Client bất đồng bộ gọi các endpoint web của www.deyecloud.com."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        email: str,
        password: str,
        *,
        org_id: str = DEFAULT_ORG_ID,
        data_center: str = DATA_CENTER_AUTO,
        base_url: str = BASE_URL,
    ) -> None:
        self._session = session
        self._email = email.strip()
        self._password = password
        self._org_id = str(org_id if org_id not in (None, "") else DEFAULT_ORG_ID)
        self._requested_dc = (data_center or DATA_CENTER_AUTO).strip().lower()
        self._base_url = base_url.rstrip("/")

        self.uc_token: str | None = None
        self.access_token: str | None = None
        self.refresh_token: str | None = None
        self.data_center: str = (
            "eu" if self._requested_dc == DATA_CENTER_AUTO else self._requested_dc
        )
        self._token_expire_at: float = 0.0
        self._auth_lock = asyncio.Lock()

    def _base_headers(self, token: str | None = None) -> dict[str, str]:
        headers = {
            "Accept": "application/json, text/plain, */*",
            "language": "en",
            "platform": PLATFORM_NAME,
            "system": SYSTEM_NAME,
        }
        if token:
            headers["Authorization"] = f"Bearer {token}"
        return headers

    async def _oauth_post(
        self,
        form_data: dict[str, str],
        *,
        bearer: str | None = None,
    ) -> dict[str, Any]:
        url = f"{self._base_url}/oauth-s/oauth/token"
        headers = self._base_headers(bearer)
        headers["Content-Type"] = "application/x-www-form-urlencoded"
        try:
            async with self._session.post(
                url,
                data=form_data,
                headers=headers,
                timeout=aiohttp.ClientTimeout(total=30),
            ) as resp:
                text = await resp.text()
                if resp.status in (400, 401, 403):
                    msg = _extract_error_message(text) or f"HTTP {resp.status}"
                    raise DeyeCloudAuthError(f"Xác thực DeyeCloud thất bại: {msg}")
                if resp.status >= 400:
                    raise DeyeCloudApiError(
                        f"Máy chủ OAuth trả HTTP {resp.status}: {text[:200]}"
                    )
                try:
                    data = json.loads(text)
                except ValueError as err:
                    raise DeyeCloudApiError(
                        f"Phản hồi OAuth không phải JSON hợp lệ: {err}"
                    ) from err
        except DeyeCloudApiError:
            raise
        except TimeoutError as err:
            raise DeyeCloudApiError("Quá thời gian chờ đăng nhập DeyeCloud") from err
        except aiohttp.ClientError as err:
            raise DeyeCloudApiError(f"Lỗi kết nối DeyeCloud: {err}") from err

        if not isinstance(data, dict) or not data.get("access_token"):
            msg = data.get("error_description") or data.get("msg") if isinstance(data, dict) else ""
            raise DeyeCloudAuthError(msg or "Không nhận được access_token từ DeyeCloud")
        return data

    async def async_login(self, org_id: str | None = None) -> dict[str, Any]:
        """Đăng nhập đầy đủ: password -> detect data_center -> switch_org."""
        async with self._auth_lock:
            return await self._async_login_locked(org_id=org_id)

    async def _async_login_locked(self, org_id: str | None = None) -> dict[str, Any]:
        target_org = str(org_id) if org_id is not None else self._org_id
        # Bước 1: Đăng nhập UC lấy uc_token
        uc_data = await self._oauth_post(
            {
                "grant_type": "password",
                "identity_type": _infer_identity_type(self._email),
                "username": self._email,
                "client_id": OAUTH_CLIENT_ID,
                "org_id": DEFAULT_ORG_ID,
                "record_flag": "0",
                "system": SYSTEM_NAME,
                "lang": "en",
                "password": hash_password(self._password),
            }
        )
        self.uc_token = str(uc_data["access_token"])

        # Bước 2: Phát hiện trung tâm dữ liệu (eu / us / in) nếu đang để auto
        if self._requested_dc == DATA_CENTER_AUTO:
            dc = await self._async_detect_data_center()
            self.data_center = dc or "eu"
        else:
            self.data_center = self._requested_dc

        # Bước 3: Chuyển sang trung tâm dữ liệu & tổ chức mục tiêu (switch_org)
        reg_data = await self._oauth_post(
            {
                "grant_type": "switch_org",
                "access_token": self.uc_token,
                "client_id": OAUTH_CLIENT_ID,
                "org_id": target_org,
                "data_center": self.data_center,
                "lang": "en",
            },
            bearer=self.uc_token,
        )
        self._org_id = target_org
        self._apply_token_response(reg_data)
        _LOGGER.debug(
            "DeyeCloud: đăng nhập thành công (dc=%s, org_id=%s)",
            self.data_center,
            self._org_id,
        )
        return reg_data

    async def _async_detect_data_center(self) -> str:
        """Đọc trung tâm dữ liệu gần nhất từ /uc-s/data-center/last-select-center."""
        url = f"{self._base_url}/uc-s/data-center/last-select-center"
        try:
            async with self._session.get(
                url,
                headers=self._base_headers(self.uc_token),
                timeout=aiohttp.ClientTimeout(total=15),
            ) as resp:
                if resp.status != 200:
                    return "eu"
                raw = (await resp.text()).strip().strip('"').lower()
                if raw in ("eu", "us", "in", "cn", "amea"):
                    return raw
        except (TimeoutError, aiohttp.ClientError):
            pass
        return "eu"

    def _apply_token_response(self, data: dict[str, Any]) -> None:
        self.access_token = str(data["access_token"])
        if data.get("refresh_token"):
            self.refresh_token = str(data["refresh_token"])
        if data.get("mdc") and str(data["mdc"]).lower() != "uc":
            self.data_center = str(data["mdc"]).lower()
        expires_in = int(data.get("expires_in") or 3600)
        # Làm mới sớm 5 phút trước khi hết hạn
        self._token_expire_at = time.monotonic() + max(60, expires_in - 300)

    async def _async_refresh_or_relogin(self) -> None:
        async with self._auth_lock:
            if self.refresh_token:
                try:
                    data = await self._oauth_post(
                        {
                            "grant_type": "refresh_token",
                            "client_id": OAUTH_CLIENT_ID,
                            "refresh_token": self.refresh_token,
                        }
                    )
                    self._apply_token_response(data)
                    _LOGGER.debug("DeyeCloud: làm mới token thành công")
                    return
                except DeyeCloudApiError:
                    _LOGGER.debug("DeyeCloud: refresh_token thất bại, đăng nhập lại")
            await self._async_login_locked()

    async def _async_ensure_token(self) -> None:
        if not self.access_token:
            await self.async_login()
        elif time.monotonic() >= self._token_expire_at:
            await self._async_refresh_or_relogin()

    async def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: Any = None,
        use_uc_token: bool = False,
        timeout_s: int = 30,
    ) -> Any:
        await self._async_ensure_token()
        url = f"{self._base_url}{path}"

        for attempt in range(2):
            token = self.uc_token if use_uc_token else self.access_token
            headers = self._base_headers(token)
            if json_body is not None:
                headers["Content-Type"] = "application/json"

            try:
                async with self._session.request(
                    method,
                    url,
                    params=params,
                    json=json_body,
                    headers=headers,
                    timeout=aiohttp.ClientTimeout(total=timeout_s),
                ) as resp:
                    if resp.status == 401 and attempt == 0:
                        await self._async_refresh_or_relogin()
                        continue
                    if resp.status == 401:
                        raise DeyeCloudAuthError("Token DeyeCloud không hợp lệ (HTTP 401)")
                    text = await resp.text()
                    if resp.status >= 400:
                        msg = _extract_error_message(text) or text[:200]
                        raise DeyeCloudApiError(
                            f"Lỗi API {method} {path} (HTTP {resp.status}): {msg}"
                        )
                    if not text.strip():
                        return None
                    try:
                        data = json.loads(text)
                    except ValueError:
                        return text.strip()
                    if (
                        isinstance(data, dict)
                        and data.get("code") in (500, "500")
                        and data.get("msg")
                    ):
                        raise DeyeCloudApiError(f"Lỗi máy chủ DeyeCloud: {data['msg']}")
                    return data
            except DeyeCloudApiError:
                raise
            except TimeoutError as err:
                raise DeyeCloudApiError(f"Quá thời gian chờ API {path}") from err
            except aiohttp.ClientError as err:
                raise DeyeCloudApiError(f"Lỗi kết nối API {path}: {err}") from err

        raise DeyeCloudAuthError("Không thể xác thực lại với DeyeCloud")

    # ------------------------------------------------------------------
    # Tài khoản, tổ chức, danh sách trạm và thiết bị
    # ------------------------------------------------------------------

    async def async_get_login_user(self) -> dict[str, Any]:
        """Thông tin người dùng hiện tại."""
        data = await self._request(
            "GET", "/user-s/acc/org/login-user", params={"language": "en"}
        )
        return data if isinstance(data, dict) else {}

    async def async_list_organizations(self) -> list[dict[str, Any]]:
        """Liệt kê tổ chức (nếu tài khoản là quản trị/thành viên tổ chức)."""
        data = await self._request(
            "GET", "/user-s/acc/org/my", params={"language": "en"}
        )
        if not isinstance(data, list):
            return []
        orgs: list[dict[str, Any]] = []
        for item in data:
            if not isinstance(item, dict):
                continue
            org = item.get("org")
            if isinstance(org, dict) and org.get("id") is not None:
                orgs.append(
                    {
                        "org_id": str(org["id"]),
                        "name": str(org.get("name") or org["id"]),
                    }
                )
        return orgs

    async def async_list_stations(self) -> list[dict[str, Any]]:
        """Liệt kê toàn bộ trạm điện trong tổ chức hiện tại."""
        stations: list[dict[str, Any]] = []
        page = 1
        size = 50
        while True:
            data = await self._request(
                "POST",
                "/maintain-s/operating/station/v2/search",
                params={"page": page, "size": size},
                json_body={"station": {}},
            )
            if not isinstance(data, dict):
                break
            rows = data.get("data") or []
            for row in rows:
                st = row.get("station") if isinstance(row, dict) else None
                if not isinstance(st, dict) or st.get("id") is None:
                    continue
                stations.append(st)
            total = int(data.get("total") or len(stations))
            if len(stations) >= total or not rows:
                break
            page += 1
        return stations

    async def async_get_station_inverters(self, station_id: int | str) -> list[dict[str, Any]]:
        """Liệt kê các biến tần thuộc 1 trạm kèm thông tin logger cha."""
        data = await self._request(
            "GET",
            f"/maintain-s/power/deye/device/{station_id}/device-list",
            params={"deviceType": "INVERTER"},
        )
        rows = data.get("data") if isinstance(data, dict) else None
        if not isinstance(rows, list):
            return []
        inverters: list[dict[str, Any]] = []
        for item in rows:
            if not isinstance(item, dict) or item.get("deviceId") is None:
                continue
            parent = item.get("parent") if isinstance(item.get("parent"), dict) else {}
            extend = item.get("extend") if isinstance(item.get("extend"), dict) else {}
            feature = _parse_json_field(item.get("featureData"))
            inverters.append(
                {
                    "device_id": int(item["deviceId"]),
                    "device_sn": str(item.get("deviceSn") or item["deviceId"]),
                    "device_name": item.get("deviceName"),
                    "product_id": str(item.get("productId") or ""),
                    "device_status": item.get("deviceStatus"),
                    "collection_time": item.get("collectionTime"),
                    "gateway_id": parent.get("deviceId"),
                    "gateway_sn": str(parent.get("deviceSn") or ""),
                    "parallel_role": str(extend.get("P_INF") or feature.get("P_INF") or ""),
                    "rated_power": extend.get("Pr1"),
                    "firmware_main": str(extend.get("MAIN") or ""),
                    "firmware_hmi": str(extend.get("HMI") or ""),
                    "feature_data": feature,
                }
            )
        return inverters

    # ------------------------------------------------------------------
    # Dữ liệu realtime trạm và biến tần
    # ------------------------------------------------------------------

    async def async_get_station_operating(self, station_id: int | str) -> dict[str, Any]:
        """Tổng quan công suất và sản lượng ngày/tháng/năm/tổng của trạm."""
        data = await self._request("GET", f"/maintain-s/operating/system/{station_id}")
        return data if isinstance(data, dict) else {}

    async def async_get_station_display(self, station_id: int | str) -> dict[str, Any]:
        """Sơ đồ dòng công suất trạm (bổ sung homeLoadPower, upsLoadPower, smartLoadPower)."""
        data = await self._request(
            "GET",
            "/maintain-s/station/display/",
            params={"stationId": str(station_id)},
        )
        return data if isinstance(data, dict) else {}

    async def async_get_device_original_data(self, device_id: int | str) -> dict[str, Any]:
        """Toàn bộ tham số realtime gốc (~140 khóa) của 1 biến tần."""
        data = await self._request(
            "GET",
            "/device-s/device/originalData",
            params={"deviceId": str(device_id)},
        )
        return data if isinstance(data, dict) else {}

    # ------------------------------------------------------------------
    # Dữ liệu lịch sử (phục vụ xuất CSV/JSON phân tích)
    # ------------------------------------------------------------------

    async def async_get_station_day_history(
        self, station_id: int | str, day: date
    ) -> dict[str, Any]:
        """Lịch sử 5 phút/điểm + thống kê ngày của cả trạm."""
        data = await self._request(
            "GET",
            f"/maintain-s/history/batteryPower/{station_id}/stats/daily",
            params={"year": day.year, "month": day.month, "day": day.day},
            timeout_s=60,
        )
        return data if isinstance(data, dict) else {}

    async def async_get_device_day_history(
        self, device_id: int | str, day: date
    ) -> list[dict[str, Any]]:
        """Lịch sử 3 phút/điểm đủ ~131 thông số của 1 biến tần trong 1 ngày."""
        data = await self._request(
            "GET",
            f"/device-s/device/{device_id}/stats/day",
            params={"day": day.strftime("%Y/%m/%d"), "lan": "en"},
            timeout_s=90,
        )
        return data if isinstance(data, list) else []

    # ------------------------------------------------------------------
    # Cài đặt biến tần từ xa (order-s / batchParam)
    # ------------------------------------------------------------------

    async def async_get_device_codes(
        self, product_id: str, device_id: int | str
    ) -> dict[str, Any]:
        """Lấy nhóm lệnh hỗ trợ của biến tần (vd group='G1114')."""
        data = await self._request(
            "GET", f"/order-s/order/manager/get-device-code/{product_id}/{device_id}"
        )
        return data if isinstance(data, dict) else {}

    async def async_get_cached_settings(
        self, device_id: int | str
    ) -> dict[str, dict[str, str]]:
        """Đọc giá trị cài đặt lưu gần nhất trên máy chủ (KHÔNG gửi lệnh xuống máy)."""
        data = await self._request(
            "GET",
            "/order-s/order/action/last/batchParam/group",
            params={"deviceId": str(device_id)},
        )
        if not isinstance(data, dict):
            return {}
        parsed: dict[str, dict[str, str]] = {}
        for group_key, entry in data.items():
            if not isinstance(entry, dict):
                continue
            analysis = _parse_json_field(entry.get("analysisResult"))
            if analysis:
                parsed[str(group_key)] = {str(k): str(v) for k, v in analysis.items()}
        return parsed

    async def async_send_control_order(
        self,
        *,
        code_group: str,
        code: str,
        operation_type: int,
        device_id: int,
        device_sn: str,
        gateway_id: int,
        gateway_sn: str,
        product_id: str,
        input_param: dict[str, dict[str, Any]],
        order_timeout: int = SETTING_ORDER_TIMEOUT,
    ) -> int:
        """Gửi lệnh đọc (operation_type=4) hoặc ghi (operation_type=5) tới biến tần."""
        payload = {
            "codeGroup": code_group or DEFAULT_CODE_GROUP,
            "code": code,
            "deviceId": int(device_id),
            "deviceSn": str(device_sn),
            "gatewayId": int(gateway_id),
            "gatewaySn": str(gateway_sn),
            "operationType": int(operation_type),
            "orderTimeout": int(order_timeout),
            "product": str(product_id),
            "extendWeb": json.dumps(
                {"inputParam": input_param}, separators=(",", ":")
            ),
        }
        data = await self._request(
            "POST",
            "/order-s/order/action/control/send",
            json_body=payload,
            timeout_s=30,
        )
        if not isinstance(data, dict) or data.get("currentTimeMillis") is None:
            raise DeyeCloudApiError(f"Máy chủ từ chối lệnh {code}")
        return int(data["currentTimeMillis"])

    async def async_get_last_single_order(
        self, device_id: int | str
    ) -> dict[str, Any]:
        """Kiểm tra trạng thái lệnh đọc/ghi gần nhất của biến tần."""
        data = await self._request(
            "GET",
            "/order-s/order/action/last/batchParam/single",
            params={"deviceId": str(device_id)},
        )
        return data if isinstance(data, dict) else {}

    async def async_wait_order_result(
        self,
        device_id: int,
        expected_code: str,
        sent_millis: int,
        *,
        timeout_s: int = SETTING_POLL_TIMEOUT,
    ) -> dict[str, Any]:
        """Chờ biến tần phản hồi lệnh (status == 666) và trả về bản ghi hoàn chỉnh."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout_s
        while loop.time() < deadline:
            await asyncio.sleep(SETTING_POLL_INTERVAL)
            order = await self.async_get_last_single_order(device_id)
            if not order:
                continue
            group_code = str(order.get("groupCode") or "")
            create_time = int(order.get("createTime") or 0)
            # Bỏ qua kết quả cũ của lệnh trước đó (cho phép lệch đồng hồ nhỏ 2 giây)
            if expected_code not in group_code or create_time < sent_millis - 2000:
                continue
            status = order.get("status")
            if status == ORDER_STATUS_DONE:
                return {
                    "order": order,
                    "analysis": _parse_json_field(order.get("analysisResult")),
                }
            if order.get("error"):
                raise DeyeCloudApiError(f"Biến tần báo lỗi lệnh {expected_code}: {order['error']}")
            # Các mã trạng thái lỗi khác 100 (đang chờ) và 666 (hoàn tất)
            if isinstance(status, int) and status not in (100, 101, 200, ORDER_STATUS_DONE):
                raise DeyeCloudApiError(
                    f"Lệnh {expected_code} không thành công (status={status})"
                )
        raise DeyeCloudApiError(
            f"Biến tần chưa xác nhận lệnh {expected_code} sau {timeout_s} giây"
        )

    async def async_read_setting_group(
        self,
        *,
        code_group: str,
        read_code: str,
        read_keys: tuple[str, ...],
        device_id: int,
        device_sn: str,
        gateway_id: int,
        gateway_sn: str,
        product_id: str,
    ) -> dict[str, str]:
        """Gửi lệnh đọc trực tiếp từ biến tần và trả về dict thanh ghi mới nhất."""
        input_param = {k: {"v": ""} for k in read_keys}
        sent_ms = await self.async_send_control_order(
            code_group=code_group,
            code=read_code,
            operation_type=OP_TYPE_READ,
            device_id=device_id,
            device_sn=device_sn,
            gateway_id=gateway_id,
            gateway_sn=gateway_sn,
            product_id=product_id,
            input_param=input_param,
        )
        res = await self.async_wait_order_result(device_id, read_code, sent_ms)
        return {str(k): str(v) for k, v in res["analysis"].items()}

    async def async_write_setting_group(
        self,
        *,
        code_group: str,
        write_code: str,
        input_param: dict[str, dict[str, Any]],
        device_id: int,
        device_sn: str,
        gateway_id: int,
        gateway_sn: str,
        product_id: str,
    ) -> dict[str, Any]:
        """Gửi lệnh ghi nhóm cài đặt và kiểm tra kết quả từng thanh ghi."""
        sent_ms = await self.async_send_control_order(
            code_group=code_group,
            code=write_code,
            operation_type=OP_TYPE_WRITE,
            device_id=device_id,
            device_sn=device_sn,
            gateway_id=gateway_id,
            gateway_sn=gateway_sn,
            product_id=product_id,
            input_param=input_param,
        )
        res = await self.async_wait_order_result(device_id, write_code, sent_ms)
        analysis = res["analysis"]
        failed = [k for k, v in analysis.items() if str(v) != "1"]
        if failed:
            raise DeyeCloudApiError(
                f"Biến tần từ chối ghi thanh ghi: {', '.join(sorted(failed))}"
            )
        return analysis


def _extract_error_message(text: str) -> str:
    try:
        j = json.loads(text)
    except ValueError:
        return ""
    if isinstance(j, dict):
        for key in ("error_description", "message", "msg", "error"):
            val = j.get(key)
            if val:
                return str(val)
    return ""
