"""Allows or blocks the internet access of a network device."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import Unauthorized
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
    """Set up the switches."""
    async_add_devices(hass, entry, async_add_entities, InternetSwitch)


class InternetSwitch(FritzManagerEntity, SwitchEntity):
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
        # Home Assistant lets every user operate switches, so check here.
        # Automations run without a user and stay allowed.
        if self._context and self._context.user_id:
            user = await self.hass.auth.async_get_user(self._context.user_id)
            if user is None or not user.is_admin:
                raise Unauthorized(context=self._context, entity_id=self.entity_id)
        await self.coordinator.async_set_internet(self._mac, allowed)
