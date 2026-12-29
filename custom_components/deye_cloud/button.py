"""Nút bấm đọc lại cài đặt trực tiếp từ biến tần Deye."""
from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import DOMAIN
from .settings import DeyeSettingEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Tạo nút đọc lại cài đặt cho từng biến tần."""
    for subentry_id, station_coord in hass.data[DOMAIN][entry.entry_id].items():
        entities = [
            DeyeRereadSettingsButton(settings_coord, "reread_settings")
            for settings_coord in station_coord.settings_coordinators.values()
        ]
        if entities:
            async_add_entities(entities, config_subentry_id=subentry_id)


class DeyeRereadSettingsButton(DeyeSettingEntity, ButtonEntity):
    """Yêu cầu biến tần gửi lại cài đặt Pin, Chế độ và Lịch TOU mới nhất."""

    async def async_press(self) -> None:
        await self.coordinator.async_reread_all()
