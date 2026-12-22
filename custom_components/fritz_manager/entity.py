"""Shared entity code."""

from __future__ import annotations

from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import Unauthorized
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .api import NetworkDevice
from .const import DOMAIN
from .coordinator import FritzManagerConfigEntry, FritzManagerCoordinator


class AdminOnlyEntity(Entity):
    """Entity that only administrators may operate.

    Home Assistant lets every user operate entities, so this checks it itself.
    Automations run without a user and stay allowed.
    """

    async def _async_require_admin(self) -> None:
        if self._context and self._context.user_id:
            user = await self.hass.auth.async_get_user(self._context.user_id)
            if user is None or not user.is_admin:
                raise Unauthorized(context=self._context, entity_id=self.entity_id)


class FritzManagerEntity(CoordinatorEntity[FritzManagerCoordinator]):
    """Entity belonging to one network device."""

    _attr_has_entity_name = True
    key: str

    def __init__(self, coordinator: FritzManagerCoordinator, mac: str) -> None:
        """Initialize."""
        super().__init__(coordinator)
        self._mac = mac
        device_key = coordinator.device_key(mac)
        self._attr_unique_id = f"{device_key}_{self.key}"
        self._attr_translation_key = self.key
        # The MAC is not registered as a connection on purpose: this keeps the
        # devices apart from those that other integrations created.
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, device_key)},
            name=coordinator.data[mac].name,
            via_device_id=coordinator.box_device_id,
        )

    @staticmethod
    def supports(device: NetworkDevice) -> bool:
        """Return whether the entity makes sense for the device."""
        return True

    @property
    def device(self) -> NetworkDevice | None:
        """Return the current data of the device."""
        return self.coordinator.data.get(self._mac)

    @property
    def available(self) -> bool:
        """Return whether the FRITZ!Box still knows the device."""
        return super().available and self.device is not None


class FritzBoxEntity(CoordinatorEntity[FritzManagerCoordinator]):
    """Entity belonging to the FRITZ!Box itself."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: FritzManagerCoordinator, key: str) -> None:
        """Initialize."""
        super().__init__(coordinator)
        unique_id = str(coordinator.config_entry.unique_id)
        self._attr_unique_id = f"{unique_id}_{key}"
        self._attr_translation_key = key
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, unique_id)})


@callback
def async_add_devices(
    hass: HomeAssistant,
    entry: FritzManagerConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
    entity_class: type[FritzManagerEntity],
) -> None:
    """Add entities for devices now and whenever new ones appear.

    The FRITZ!Box remembers devices for a long time. One that is offline gets
    entities only when it already had them, so old entries do not pile up.
    """
    coordinator = entry.runtime_data
    registered = {
        item.unique_id
        for item in er.async_entries_for_config_entry(
            er.async_get(hass), entry.entry_id
        )
    }
    added: set[str] = set()

    @callback
    def add_new() -> None:
        new = [
            mac
            for mac, device in coordinator.data.items()
            if mac not in added
            and not coordinator.is_box(mac)
            and entity_class.supports(device)
            and (
                device.active
                or f"{coordinator.device_key(mac)}_{entity_class.key}" in registered
            )
        ]
        added.update(new)
        async_add_entities(entity_class(coordinator, mac) for mac in new)

    add_new()
    entry.async_on_unload(coordinator.async_add_listener(add_new))
