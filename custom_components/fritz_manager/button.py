"""Wakes wired devices."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .api import NetworkDevice
from .coordinator import FritzManagerConfigEntry
from .entity import FritzManagerEntity, async_add_devices

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant,
    entry: FritzManagerConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the platform."""
    async_add_devices(hass, entry, async_add_entities, WakeButton)


class WakeButton(FritzManagerEntity, ButtonEntity):
    """Send a Wake on LAN packet."""

    key = "wake"

    @staticmethod
    def supports(device: NetworkDevice) -> bool:
        """Wake on LAN needs a cable."""
        return device.connection == "Ethernet"

    async def async_press(self) -> None:
        """Wake the device."""
        await self.coordinator.async_wake(self._mac)
