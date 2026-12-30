"""Deye Cloud Inverter integration cho Home Assistant."""
from __future__ import annotations

import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers import config_validation as cv, device_registry as dr
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.typing import ConfigType

from .api import DeyeCloudApi, DeyeCloudApiError, DeyeCloudAuthError
from .const import (
    CONF_DATA_CENTER,
    CONF_EMAIL,
    CONF_ORG_ID,
    CONF_PASSWORD,
    CONF_SCAN_INTERVAL,
    CONF_STATION_ID,
    CONF_STATION_NAME,
    DATA_CENTER_AUTO,
    DEFAULT_ORG_ID,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    SUBENTRY_TYPE_STATION,
)
from .coordinator import DeyeStationCoordinator
from .sensor import station_device_info
from .services import async_setup_services
from .settings import DeyeSettingsCoordinator

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [
    Platform.BUTTON,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SENSOR,
    Platform.SWITCH,
    Platform.TEXT,
]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Đăng ký service dùng chung cho mọi config entry."""
    async_setup_services(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Thiết lập tài khoản DeyeCloud và toàn bộ subentry trạm bên dưới."""
    api = DeyeCloudApi(
        async_get_clientsession(hass),
        entry.data[CONF_EMAIL],
        entry.data[CONF_PASSWORD],
        org_id=str(entry.data.get(CONF_ORG_ID, DEFAULT_ORG_ID)),
        data_center=str(entry.data.get(CONF_DATA_CENTER, DATA_CENTER_AUTO)),
    )
    try:
        await api.async_login()
    except DeyeCloudAuthError as err:
        raise ConfigEntryAuthFailed(str(err)) from err
    except DeyeCloudApiError as err:
        raise ConfigEntryNotReady(str(err)) from err

    scan_interval = int(
        entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
    )

    coordinators: dict[str, DeyeStationCoordinator] = {}
    for subentry in entry.subentries.values():
        if subentry.subentry_type != SUBENTRY_TYPE_STATION:
            continue
        station_id = int(subentry.data[CONF_STATION_ID])
        station_name = str(
            subentry.data.get(CONF_STATION_NAME) or subentry.title or station_id
        )
        coord = DeyeStationCoordinator(
            hass,
            entry,
            api,
            station_id,
            station_name,
            scan_interval=scan_interval,
        )
        await coord.async_config_entry_first_refresh()

        station_info = station_device_info(
            station_id, station_name, coord.account_email
        )
        station_device = dr.async_get(hass).async_get_or_create(
            config_entry_id=entry.entry_id,
            config_subentry_id=subentry.subentry_id,
            identifiers=station_info.identifiers,
            name=station_info.name,
            manufacturer=station_info.manufacturer,
            model=station_info.model,
            serial_number=station_info.serial_number,
        )
        coord.station_device_id = station_device.id

        # Tạo settings coordinator cho từng biến tần (chỉ poll khi có entity bật)
        for dev_id, meta in coord.inverters_meta.items():
            if meta.get("gateway_id") and meta.get("gateway_sn") and meta.get("product_id"):
                coord.settings_coordinators[dev_id] = DeyeSettingsCoordinator(
                    hass,
                    entry,
                    api,
                    station_id,
                    station_name,
                    meta,
                    station_device_id=coord.station_device_id,
                )

        coordinators[subentry.subentry_id] = coord

    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinators
    entry.async_on_unload(entry.add_update_listener(_async_reload))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def _async_reload(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Nạp lại entry khi thêm/xoá trạm hoặc thay đổi options."""
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Gỡ config entry."""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        hass.data[DOMAIN].pop(entry.entry_id, None)
    return unload_ok
