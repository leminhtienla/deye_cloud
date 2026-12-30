"""DataUpdateCoordinator cho Deye Cloud Inverter (trạm + các biến tần)."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import timedelta
import logging
from typing import TYPE_CHECKING, Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import DeyeCloudApi, DeyeCloudApiError, DeyeCloudAuthError
from .const import CONF_EMAIL, DEFAULT_SCAN_INTERVAL

if TYPE_CHECKING:
    from .settings import DeyeSettingsCoordinator

_LOGGER = logging.getLogger(__name__)


@dataclass
class StationSnapshot:
    """Dữ liệu đồng bộ trong một chu kỳ quét của 1 trạm điện Deye."""

    station_id: int
    station_name: str
    operating: dict[str, Any] = field(default_factory=dict)
    display: dict[str, Any] = field(default_factory=dict)
    inverters_meta: dict[int, dict[str, Any]] = field(default_factory=dict)
    inverters_data: dict[int, dict[str, Any]] = field(default_factory=dict)


class DeyeStationCoordinator(DataUpdateCoordinator[StationSnapshot]):
    """Coordinator poll dữ liệu của 1 trạm Deye và toàn bộ biến tần bên trong."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        api: DeyeCloudApi,
        station_id: int,
        station_name: str,
        *,
        scan_interval: int = DEFAULT_SCAN_INTERVAL,
    ) -> None:
        self.api = api
        self.station_id = int(station_id)
        self.station_name = station_name
        self.account_email = str(entry.data.get(CONF_EMAIL, "")).strip()
        self.station_device_id: str | None = None
        self.inverters_meta: dict[int, dict[str, Any]] = {}
        # Bản đồ device_id -> DeyeSettingsCoordinator (khởi tạo sau khi có danh sách máy)
        self.settings_coordinators: dict[int, DeyeSettingsCoordinator] = {}

        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"deye_cloud_station_{station_id}",
            update_interval=timedelta(seconds=scan_interval),
        )

    async def _async_update_data(self) -> StationSnapshot:
        try:
            operating = await self.api.async_get_station_operating(self.station_id)
            try:
                display = await self.api.async_get_station_display(self.station_id)
            except DeyeCloudApiError as err:
                _LOGGER.debug(
                    "Không lấy được station/display trạm %s: %s", self.station_id, err
                )
                display = {}

            inverters = await self.api.async_get_station_inverters(self.station_id)
            meta_map: dict[int, dict[str, Any]] = {}
            data_map: dict[int, dict[str, Any]] = {}

            for inv in inverters:
                dev_id = inv["device_id"]
                meta_map[dev_id] = inv
                try:
                    raw = await self.api.async_get_device_original_data(dev_id)
                except DeyeCloudAuthError:
                    raise
                except DeyeCloudApiError as err:
                    _LOGGER.warning(
                        "Không đọc được originalData biến tần %s (%s): %s",
                        inv.get("device_sn"),
                        dev_id,
                        err,
                    )
                    # Dự phòng từ featureData nếu originalData lỗi tạm thời
                    raw = dict(inv.get("feature_data") or {})
                data_map[dev_id] = raw

            self.inverters_meta = meta_map
            return StationSnapshot(
                station_id=self.station_id,
                station_name=self.station_name,
                operating=operating,
                display=display,
                inverters_meta=meta_map,
                inverters_data=data_map,
            )
        except DeyeCloudAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except DeyeCloudApiError as err:
            raise UpdateFailed(
                f"Lỗi cập nhật trạm Deye {self.station_name} ({self.station_id}): {err}"
            ) from err
