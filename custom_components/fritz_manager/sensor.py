"""Numbers about the network."""

from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.const import EntityCategory, UnitOfDataRate
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import FritzManagerConfigEntry
from .entity import FritzBoxEntity, FritzManagerEntity, async_add_devices

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: FritzManagerConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the platform."""
    coordinator = entry.runtime_data
    entities: list[SensorEntity] = [
        OnlineCount(coordinator, "devices_online"),
        BlockedCount(coordinator, "devices_blocked"),
    ]
    entities += [
        ChannelSensor(coordinator, index) for index in coordinator.extras.channels
    ]
    if coordinator.extras.missed_calls is not None:
        entities.append(MissedCalls(coordinator, "missed_calls"))
    async_add_entities(entities)
    async_add_devices(hass, entry, async_add_entities, SpeedSensor)


class SpeedSensor(FritzManagerEntity, SensorEntity):
    """Link speed of a device."""

    key = "speed"
    _attr_device_class = SensorDeviceClass.DATA_RATE
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = UnitOfDataRate.MEGABITS_PER_SECOND
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    # Changes often and would fill the database for every single device.
    _attr_entity_registry_enabled_default = False

    @property
    def native_value(self) -> int | None:
        """Return the speed."""
        return self.device.speed if self.device else None


class OnlineCount(FritzBoxEntity, SensorEntity):
    """Number of connected devices."""

    _attr_state_class = SensorStateClass.MEASUREMENT

    @property
    def native_value(self) -> int:
        """Return the number."""
        return sum(
            device.active and not self.coordinator.is_box(mac)
            for mac, device in self.coordinator.data.items()
        )


class BlockedCount(FritzBoxEntity, SensorEntity):
    """Number of devices without internet access."""

    @property
    def native_value(self) -> int:
        """Return the number."""
        return len(self._blocked)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return their names."""
        return {"devices": self._blocked}

    @property
    def _blocked(self) -> list[str]:
        return sorted(
            device.name
            for device in self.coordinator.data.values()
            if device.internet is False
        )


class ChannelSensor(FritzBoxEntity, SensorEntity):
    """Wi-Fi channel in use."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator, index: int) -> None:
        """Initialize."""
        super().__init__(coordinator, f"wifi_channel_{index}")
        self._index = index

    @property
    def native_value(self) -> int | None:
        """Return the channel."""
        return self.coordinator.extras.channels.get(self._index)


class MissedCalls(FritzBoxEntity, SensorEntity):
    """Missed calls today. Needs the permission for the call list."""

    @property
    def native_value(self) -> int | None:
        """Return the number."""
        return self.coordinator.extras.missed_calls
