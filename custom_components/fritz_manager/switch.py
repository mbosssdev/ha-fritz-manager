"""Switches for network devices and the FRITZ!Box."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .api import NetworkDevice
from .coordinator import FritzManagerConfigEntry
from .entity import (
    AdminOnlyEntity,
    FritzBoxEntity,
    FritzManagerEntity,
    async_add_devices,
)

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant,
    entry: FritzManagerConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the switches."""
    async_add_devices(hass, entry, async_add_entities, InternetSwitch)
    async_add_devices(hass, entry, async_add_entities, PrioritySwitch)
    coordinator = entry.runtime_data
    async_add_entities(
        [AlarmSwitch(coordinator, index) for index in coordinator.extras.alarms]
        + [ServerSwitch(coordinator, key) for key in coordinator.extras.servers]
    )


class InternetSwitch(AdminOnlyEntity, FritzManagerEntity, SwitchEntity):
    """On means the device may use the internet."""

    key = "internet"
    # Keeps the switch away from voice assistants and from "turn everything off".
    _attr_entity_category = EntityCategory.CONFIG

    @staticmethod
    def supports(device: NetworkDevice) -> bool:
        """The FRITZ!Box can only block devices that have an address."""
        return bool(device.ip)

    @property
    def is_on(self) -> bool | None:
        """Return whether access is allowed; None when not reported."""
        return self.device.internet if self.device else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Tell an individual lock from one that comes from a profile."""
        return {"locked": self.device.locked} if self.device else None

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Allow internet access."""
        await self._async_set(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Block internet access."""
        await self._async_set(False)

    async def _async_set(self, allowed: bool) -> None:
        await self._async_require_admin()
        await self.coordinator.async_set_internet(self._mac, allowed)


class PrioritySwitch(AdminOnlyEntity, FritzManagerEntity, SwitchEntity):
    """On means the device is preferred when the connection is busy."""

    key = "priority"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_entity_registry_enabled_default = False

    @staticmethod
    def supports(device: NetworkDevice) -> bool:
        """The FRITZ!Box needs an address."""
        return bool(device.ip) and device.priority is not None

    @property
    def is_on(self) -> bool | None:
        """Return whether the device is preferred."""
        return self.device.priority if self.device else None

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Prefer the device."""
        await self._async_require_admin()
        await self.coordinator.async_set_priority(self._mac, True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Treat the device like all others."""
        await self._async_require_admin()
        await self.coordinator.async_set_priority(self._mac, False)


class AlarmSwitch(AdminOnlyEntity, FritzBoxEntity, SwitchEntity):
    """An alarm clock that rings a phone."""

    def __init__(self, coordinator, index: int) -> None:
        """Initialize."""
        super().__init__(coordinator, f"alarm_{index}")
        self._index = index
        self._attr_translation_key = "alarm"
        self._attr_translation_placeholders = {"number": str(index + 1)}

    @property
    def is_on(self) -> bool | None:
        """Return whether the alarm is set."""
        alarm = self.coordinator.extras.alarms.get(self._index)
        return alarm.enabled if alarm else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return when and where it rings."""
        if (alarm := self.coordinator.extras.alarms.get(self._index)) is None:
            return None
        return {
            "alarm_name": alarm.name,
            "time": alarm.time,
            "weekdays": alarm.weekdays,
            "phone": alarm.phone,
        }

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Set the alarm."""
        await self._async_set(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn the alarm off."""
        await self._async_set(False)

    async def _async_set(self, enabled: bool) -> None:
        await self._async_require_admin()
        await self.coordinator.async_set_box(
            self.coordinator.client.set_alarm, self._index, enabled
        )


class ServerSwitch(AdminOnlyEntity, FritzBoxEntity, SwitchEntity):
    """A file server in the home network."""

    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator, key: str) -> None:
        """Initialize."""
        super().__init__(coordinator, f"server_{key}")
        self._key = key

    @property
    def is_on(self) -> bool | None:
        """Return whether the server runs."""
        return self.coordinator.extras.servers.get(self._key)

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Start the server."""
        await self._async_set(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Stop the server."""
        await self._async_set(False)

    async def _async_set(self, enabled: bool) -> None:
        await self._async_require_admin()
        await self.coordinator.async_set_box(
            self.coordinator.client.set_server, self._key, enabled
        )
