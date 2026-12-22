"""Reports devices that join the network for the first time."""

from __future__ import annotations

from homeassistant.components.event import EventEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .api import NetworkDevice
from .coordinator import FritzManagerConfigEntry
from .entity import FritzBoxEntity

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: FritzManagerConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the platform."""
    async_add_entities([NewDeviceEvent(entry.runtime_data, "new_device")])


class NewDeviceEvent(FritzBoxEntity, EventEntity):
    """Fires once per new device."""

    _attr_event_types = ["new_device"]

    async def async_added_to_hass(self) -> None:
        """Start listening."""
        await super().async_added_to_hass()
        self.async_on_remove(
            self.coordinator.async_listen_new_device(self._handle_new_device)
        )

    @callback
    def _handle_new_device(self, device: NetworkDevice) -> None:
        self._trigger_event(
            "new_device",
            {"name": device.name, "ip_address": device.ip, "mac_address": device.mac},
        )
        self.async_write_ha_state()
