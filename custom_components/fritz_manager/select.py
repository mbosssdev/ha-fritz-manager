"""Assigns access profiles to network devices."""

from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .api import NetworkDevice
from .coordinator import FritzManagerConfigEntry
from .entity import AdminOnlyEntity, FritzManagerEntity, async_add_devices

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant,
    entry: FritzManagerConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the platform."""
    if entry.runtime_data.extras.profiles:
        async_add_devices(hass, entry, async_add_entities, ProfileSelect)


class ProfileSelect(AdminOnlyEntity, FritzManagerEntity, SelectEntity):
    """Access profile of a device."""

    key = "profile"
    _attr_entity_category = EntityCategory.CONFIG

    @staticmethod
    def supports(device: NetworkDevice) -> bool:
        """Guests have a fixed profile, and an address is needed."""
        return bool(device.ip and device.profile) and not device.guest

    @property
    def options(self) -> list[str]:
        """Return the names of all profiles."""
        return list(self.coordinator.extras.profiles.values())

    @property
    def current_option(self) -> str | None:
        """Return the name of the assigned profile."""
        if self.device is None:
            return None
        return self.coordinator.extras.profiles.get(self.device.profile)

    async def async_select_option(self, option: str) -> None:
        """Assign a profile."""
        await self._async_require_admin()
        for profile_id, name in self.coordinator.extras.profiles.items():
            if name == option:
                await self.coordinator.async_set_profile(self._mac, profile_id)
