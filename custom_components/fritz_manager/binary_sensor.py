"""Shows whether a network device is online."""

from __future__ import annotations

from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import FritzManagerConfigEntry
from .entity import FritzManagerEntity, async_add_devices

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: FritzManagerConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the sensors."""
    async_add_devices(hass, entry, async_add_entities, OnlineSensor)


class OnlineSensor(FritzManagerEntity, BinarySensorEntity):
    """Online state of a device."""

    key = "online"
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def is_on(self) -> bool | None:
        """Return whether the device is connected."""
        return self.device.active if self.device else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return the network details."""
        if (device := self.device) is None:
            return None
        return {
            "ip_address": device.ip,
            "mac_address": device.mac,
            "connection": device.connection,
            "guest": device.guest,
            "connected_to": device.connected_to,
            "ssid": device.ssid,
        }
