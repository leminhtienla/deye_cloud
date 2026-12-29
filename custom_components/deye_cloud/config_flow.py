"""Config flow, Subentry flow và Options flow cho Deye Cloud Inverter."""
from __future__ import annotations

from collections.abc import Mapping
import logging
from typing import Any

import voluptuous as vol

from homeassistant import config_entries
from homeassistant.config_entries import ConfigEntry, ConfigSubentryData
from homeassistant.core import HomeAssistant, callback
from homeassistant.data_entry_flow import AbortFlow
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .api import DeyeCloudApi, DeyeCloudApiError, DeyeCloudAuthError
from .const import (
    CONF_DATA_CENTER,
    CONF_EMAIL,
    CONF_ORG_ID,
    CONF_ORG_NAME,
    CONF_PASSWORD,
    CONF_SCAN_INTERVAL,
    CONF_STATION_ID,
    CONF_STATION_NAME,
    CONF_STATIONS,
    DATA_CENTER_AUTO,
    DATA_CENTERS,
    DEFAULT_ORG_ID,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    MAX_SCAN_INTERVAL,
    MIN_SCAN_INTERVAL,
    SUBENTRY_TYPE_STATION,
)

_LOGGER = logging.getLogger(__name__)


def _dc_selector() -> SelectSelector:
    return SelectSelector(
        SelectSelectorConfig(
            options=list(DATA_CENTERS),
            mode=SelectSelectorMode.DROPDOWN,
            translation_key="data_center",
        )
    )


STEP_USER_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_EMAIL): str,
        vol.Required(CONF_PASSWORD): TextSelector(
            TextSelectorConfig(type=TextSelectorType.PASSWORD)
        ),
        vol.Optional(CONF_DATA_CENTER, default=DATA_CENTER_AUTO): _dc_selector(),
    }
)


def _format_station_label(station: dict[str, Any]) -> str:
    sid = station.get("id")
    name = str(station.get("name") or sid)
    parts = [name]
    cap = station.get("installedCapacity")
    if cap not in (None, "", 0):
        parts.append(f"{cap} kWp")
    status = str(station.get("networkStatus") or "").strip()
    if status:
        parts.append(status)
    return " · ".join(parts) + f" ({sid})"


def _configured_station_ids(hass: HomeAssistant, entry: ConfigEntry) -> set[str]:
    return {
        str(sub.data.get(CONF_STATION_ID))
        for sub in entry.subentries.values()
        if sub.subentry_type == SUBENTRY_TYPE_STATION
        and sub.data.get(CONF_STATION_ID) is not None
    }


class DeyeCloudConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Config flow kết nối tài khoản DeyeCloud và chọn trạm ban đầu."""

    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(
        config_entry: ConfigEntry,
    ) -> config_entries.OptionsFlow:
        return DeyeCloudOptionsFlow()

    @classmethod
    @callback
    def async_get_supported_subentry_types(
        cls, config_entry: ConfigEntry
    ) -> dict[str, type[config_entries.ConfigSubentryFlow]]:
        return {SUBENTRY_TYPE_STATION: DeyeStationSubentryFlow}

    def __init__(self) -> None:
        self._email: str = ""
        self._password: str = ""
        self._data_center: str = DATA_CENTER_AUTO
        self._org_id: str = DEFAULT_ORG_ID
        self._org_name: str = "Tài khoản cá nhân"
        self._orgs: list[dict[str, Any]] = []
        self._stations: list[dict[str, Any]] = []
        self._api: DeyeCloudApi | None = None

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.FlowResult:
        """Bước 1: Nhập email, mật khẩu và trung tâm dữ liệu."""
        errors: dict[str, str] = {}
        if user_input is not None:
            self._email = user_input[CONF_EMAIL].strip()
            self._password = user_input[CONF_PASSWORD]
            self._data_center = user_input.get(CONF_DATA_CENTER, DATA_CENTER_AUTO)

            api = DeyeCloudApi(
                async_get_clientsession(self.hass),
                self._email,
                self._password,
                org_id=DEFAULT_ORG_ID,
                data_center=self._data_center,
            )
            try:
                await api.async_login()
                self._api = api
                self._orgs = await api.async_list_organizations()
                if self._orgs:
                    return await self.async_step_select_org()
                self._stations = await api.async_list_stations()
                if not self._stations:
                    errors["base"] = "no_stations"
                else:
                    return await self._async_enter_stations_step()
            except AbortFlow:
                raise
            except DeyeCloudAuthError:
                errors["base"] = "invalid_auth"
            except DeyeCloudApiError:
                errors["base"] = "cannot_connect"
            except Exception:  # noqa: BLE001
                _LOGGER.exception("Lỗi không xác định khi đăng nhập DeyeCloud")
                errors["base"] = "unknown"

        return self.async_show_form(
            step_id="user", data_schema=STEP_USER_SCHEMA, errors=errors
        )

    async def async_step_select_org(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.FlowResult:
        """Bước 2 (tùy chọn): Chọn tài khoản cá nhân (org_id=0) hoặc 1 tổ chức."""
        errors: dict[str, str] = {}
        assert self._api is not None

        org_map = {DEFAULT_ORG_ID: "Tài khoản cá nhân (mặc định)"}
        for org in self._orgs:
            org_map[str(org["org_id"])] = f"{org['name']} (Org {org['org_id']})"

        if user_input is not None:
            chosen_org = str(user_input[CONF_ORG_ID])
            self._org_id = chosen_org
            self._org_name = org_map.get(chosen_org, chosen_org)
            try:
                await self._api.async_login(org_id=chosen_org)
                self._stations = await self._api.async_list_stations()
                if not self._stations:
                    errors["base"] = "no_stations"
                else:
                    return await self._async_enter_stations_step()
            except AbortFlow:
                raise
            except DeyeCloudAuthError:
                errors["base"] = "invalid_auth"
            except DeyeCloudApiError:
                errors["base"] = "cannot_connect"
            except Exception:  # noqa: BLE001
                _LOGGER.exception("Lỗi khi chuyển tổ chức DeyeCloud")
                errors["base"] = "unknown"

        options = [
            SelectOptionDict(value=oid, label=label) for oid, label in org_map.items()
        ]
        schema = vol.Schema(
            {
                vol.Required(CONF_ORG_ID, default=DEFAULT_ORG_ID): SelectSelector(
                    SelectSelectorConfig(
                        options=options, mode=SelectSelectorMode.DROPDOWN
                    )
                )
            }
        )
        return self.async_show_form(
            step_id="select_org",
            data_schema=schema,
            errors=errors,
            description_placeholders={"count": str(len(self._orgs))},
        )

    async def _async_enter_stations_step(self) -> config_entries.FlowResult:
        await self.async_set_unique_id(f"{self._email.lower()}_{self._org_id}")
        self._abort_if_unique_id_configured()
        return await self.async_step_select_stations()

    async def async_step_select_stations(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.FlowResult:
        """Bước cuối: Chọn 1 hoặc nhiều trạm điện để khởi tạo ngay."""
        errors: dict[str, str] = {}
        station_map = {str(st["id"]): st for st in self._stations}

        if not station_map:
            errors["base"] = "no_stations"

        if user_input is not None:
            chosen_ids = list(user_input.get(CONF_STATIONS) or [])
            if not chosen_ids:
                errors["base"] = "select_at_least_one"
            else:
                subentries: list[ConfigSubentryData] = []
                for sid in chosen_ids:
                    st = station_map.get(str(sid))
                    if not st:
                        continue
                    sname = str(st.get("name") or sid)
                    subentries.append(
                        ConfigSubentryData(
                            data={
                                CONF_STATION_ID: int(sid),
                                CONF_STATION_NAME: sname,
                            },
                            subentry_type=SUBENTRY_TYPE_STATION,
                            title=sname,
                            unique_id=str(sid),
                        )
                    )

                title = (
                    f"DeyeCloud ({self._email})"
                    if self._org_id == DEFAULT_ORG_ID
                    else f"DeyeCloud ({self._email} · {self._org_name})"
                )
                return self.async_create_entry(
                    title=title,
                    data={
                        CONF_EMAIL: self._email,
                        CONF_PASSWORD: self._password,
                        CONF_ORG_ID: self._org_id,
                        CONF_ORG_NAME: self._org_name,
                        CONF_DATA_CENTER: self._data_center,
                    },
                    subentries=subentries,
                )

        options = [
            SelectOptionDict(value=sid, label=_format_station_label(st))
            for sid, st in station_map.items()
        ]
        # Mặc định chọn sẵn các trạm có thiết bị hoạt động bình thường
        default_selected = [
            sid
            for sid, st in station_map.items()
            if str(st.get("networkStatus") or "").upper() != "NO_DEVICE"
        ]
        schema = vol.Schema(
            {
                vol.Required(CONF_STATIONS, default=default_selected): SelectSelector(
                    SelectSelectorConfig(
                        options=options,
                        multiple=True,
                        mode=SelectSelectorMode.LIST,
                    )
                )
            }
        )
        return self.async_show_form(
            step_id="select_stations",
            data_schema=schema,
            errors=errors,
            description_placeholders={
                "count": str(len(station_map)),
                "org_name": self._org_name,
            },
        )

    def _current_entry(self) -> ConfigEntry:
        if self.source == config_entries.SOURCE_REAUTH:
            return self._get_reauth_entry()
        return self._get_reconfigure_entry()

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> config_entries.FlowResult:
        """Đăng nhập lại khi mật khẩu hoặc phiên đổi trên DeyeCloud."""
        return await self.async_step_reconfigure()

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.FlowResult:
        """Cập nhật mật khẩu / data center mà không mất subentry và lịch sử."""
        entry = self._current_entry()
        errors: dict[str, str] = {}

        if user_input is not None:
            new_pw = user_input[CONF_PASSWORD]
            new_dc = user_input.get(
                CONF_DATA_CENTER, entry.data.get(CONF_DATA_CENTER, DATA_CENTER_AUTO)
            )
            api = DeyeCloudApi(
                async_get_clientsession(self.hass),
                entry.data[CONF_EMAIL],
                new_pw,
                org_id=str(entry.data.get(CONF_ORG_ID, DEFAULT_ORG_ID)),
                data_center=new_dc,
            )
            try:
                await api.async_login()
            except DeyeCloudAuthError:
                errors["base"] = "invalid_auth"
            except DeyeCloudApiError:
                errors["base"] = "cannot_connect"
            except Exception:  # noqa: BLE001
                _LOGGER.exception("Lỗi khi cấu hình lại DeyeCloud")
                errors["base"] = "unknown"
            else:
                new_data = {
                    **entry.data,
                    CONF_PASSWORD: new_pw,
                    CONF_DATA_CENTER: new_dc,
                }
                reload_here = not entry.update_listeners
                self.hass.config_entries.async_update_entry(entry, data=new_data)
                if reload_here:
                    self.hass.config_entries.async_schedule_reload(entry.entry_id)
                return self.async_abort(
                    reason=(
                        "reauth_successful"
                        if self.source == config_entries.SOURCE_REAUTH
                        else "reconfigure_successful"
                    )
                )

        schema = vol.Schema(
            {
                vol.Required(CONF_PASSWORD): TextSelector(
                    TextSelectorConfig(type=TextSelectorType.PASSWORD)
                ),
                vol.Optional(
                    CONF_DATA_CENTER,
                    default=entry.data.get(CONF_DATA_CENTER, DATA_CENTER_AUTO),
                ): _dc_selector(),
            }
        )
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=schema,
            errors=errors,
            description_placeholders={"email": entry.data.get(CONF_EMAIL, "")},
        )


class DeyeCloudOptionsFlow(config_entries.OptionsFlow):
    """Tùy chọn chu kỳ cập nhật dữ liệu."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.FlowResult:
        if user_input is not None:
            return self.async_create_entry(
                title="",
                data={CONF_SCAN_INTERVAL: int(user_input[CONF_SCAN_INTERVAL])},
            )
        current = int(
            self.config_entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
        )
        schema = vol.Schema(
            {
                vol.Required(CONF_SCAN_INTERVAL, default=current): NumberSelector(
                    NumberSelectorConfig(
                        min=MIN_SCAN_INTERVAL,
                        max=MAX_SCAN_INTERVAL,
                        step=10,
                        mode=NumberSelectorMode.BOX,
                    )
                )
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema)


class DeyeStationSubentryFlow(config_entries.ConfigSubentryFlow):
    """Thêm 1 trạm điện mới vào tài khoản DeyeCloud đã lưu."""

    def __init__(self) -> None:
        self._available_stations: list[dict[str, Any]] = []

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.SubentryFlowResult:
        errors: dict[str, str] = {}
        entry = self._get_entry()
        configured = _configured_station_ids(self.hass, entry)

        if not self._available_stations:
            api = DeyeCloudApi(
                async_get_clientsession(self.hass),
                entry.data[CONF_EMAIL],
                entry.data[CONF_PASSWORD],
                org_id=str(entry.data.get(CONF_ORG_ID, DEFAULT_ORG_ID)),
                data_center=str(entry.data.get(CONF_DATA_CENTER, DATA_CENTER_AUTO)),
            )
            try:
                await api.async_login()
                all_stations = await api.async_list_stations()
            except DeyeCloudAuthError:
                return self.async_abort(reason="invalid_auth")
            except DeyeCloudApiError:
                return self.async_abort(reason="cannot_connect")

            self._available_stations = [
                st for st in all_stations if str(st.get("id")) not in configured
            ]
            if not self._available_stations:
                return self.async_abort(reason="no_available_stations")

        station_map = {str(st["id"]): st for st in self._available_stations}

        if user_input is not None:
            sid = str(user_input[CONF_STATION_ID])
            if sid in configured:
                return self.async_abort(reason="already_configured")
            st = station_map[sid]
            custom_name = (user_input.get(CONF_STATION_NAME) or "").strip()
            sname = custom_name or str(st.get("name") or sid)
            return self.async_create_entry(
                title=sname,
                data={
                    CONF_STATION_ID: int(sid),
                    CONF_STATION_NAME: sname,
                },
                unique_id=sid,
            )

        options = [
            SelectOptionDict(value=sid, label=_format_station_label(st))
            for sid, st in station_map.items()
        ]
        schema = vol.Schema(
            {
                vol.Required(CONF_STATION_ID): SelectSelector(
                    SelectSelectorConfig(
                        options=options, mode=SelectSelectorMode.DROPDOWN
                    )
                ),
                vol.Optional(CONF_STATION_NAME, default=""): str,
            }
        )
        return self.async_show_form(
            step_id="user",
            data_schema=schema,
            errors=errors,
            description_placeholders={"count": str(len(options))},
        )
