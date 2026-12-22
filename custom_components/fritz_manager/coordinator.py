"""Polls the FRITZ!Box and carries out changes."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
import logging

from homeassistant.components import network
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import (
    BoxExtras,
    BoxInfo,
    FritzClient,
    FritzManagerAuthError,
    FritzManagerConfirmationError,
    FritzManagerError,
    NetworkDevice,
)
from .const import DOMAIN, EXTRAS_EVERY, SCAN_INTERVAL

_LOGGER = logging.getLogger(__name__)

type FritzManagerConfigEntry = ConfigEntry[FritzManagerCoordinator]


class FritzManagerCoordinator(DataUpdateCoordinator[dict[str, NetworkDevice]]):
    """Holds the device list of one FRITZ!Box."""

    config_entry: FritzManagerConfigEntry
    box: BoxInfo
    box_device_id: str
    extras: BoxExtras

    def __init__(
        self, hass: HomeAssistant, entry: FritzManagerConfigEntry, client: FritzClient
    ) -> None:
        """Initialize."""
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=SCAN_INTERVAL,
        )
        self.client = client
        self._polls = 0
        self._known: set[str] | None = None
        self._store: Store[list[str]] = Store(hass, 1, f"{DOMAIN}.{entry.entry_id}")
        self._new_device_listeners: list[Callable[[NetworkDevice], None]] = []

    async def _async_setup(self) -> None:
        self.box = await self._async_read(self.client.get_info)
        if (stored := await self._store.async_load()) is not None:
            self._known = set(stored)

    async def _async_update_data(self) -> dict[str, NetworkDevice]:
        devices = await self._async_read(self.client.get_devices)
        if self._polls % EXTRAS_EVERY == 0:
            self.extras = await self.hass.async_add_executor_job(
                self.client.get_extras, dt_util.now().date()
            )
        self._polls += 1
        self._sync_names(devices)
        await self._async_report_new(devices)
        return devices

    async def _async_report_new(self, devices: dict[str, NetworkDevice]) -> None:
        """Tell listeners about devices never seen before."""
        new = devices.keys() - (self._known or set())
        if self._known is not None:
            for mac in new:
                for listener in self._new_device_listeners:
                    listener(devices[mac])
        if new or self._known is None:
            self._known = (self._known or set()) | new
            await self._store.async_save(sorted(self._known))

    @callback
    def async_listen_new_device(
        self, listener: Callable[[NetworkDevice], None]
    ) -> CALLBACK_TYPE:
        """Call the listener for every new device."""
        self._new_device_listeners.append(listener)
        return lambda: self._new_device_listeners.remove(listener)

    def is_box(self, mac: str) -> bool:
        """Return whether this is the FRITZ!Box's own entry in the list."""
        return mac.replace(":", "") == self.box.serial.upper()

    async def _async_read(self, func):
        try:
            return await self.hass.async_add_executor_job(func)
        except FritzManagerAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except FritzManagerError as err:
            raise UpdateFailed(str(err)) from err

    def _sync_names(self, devices: dict[str, NetworkDevice]) -> None:
        """Follow names changed in the FRITZ!Box; a name given in HA still wins."""
        registry = dr.async_get(self.hass)
        for device in devices.values():
            entry = registry.async_get_device_by_identifier(
                (DOMAIN, self.device_key(device.mac)), self.config_entry.entry_id
            )
            if entry and entry.name != device.name:
                registry.async_update_device(entry.id, name=device.name)

    def device_key(self, mac: str) -> str:
        """Return the unique key of a device behind this box."""
        return f"{self.config_entry.unique_id}_{mac}"

    async def _async_write(self, func, *args):
        try:
            return await self.async_call(func, *args)
        finally:
            await self.async_request_refresh()

    async def async_call(self, func, *args):
        """Run a client method for the user and translate its errors."""
        try:
            return await self.hass.async_add_executor_job(func, *args)
        except FritzManagerConfirmationError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="confirmation_required"
            ) from err
        except FritzManagerError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="request_failed",
                translation_placeholders={"error": str(err)},
            ) from err

    async def async_rename(self, mac: str, name: str) -> None:
        """Rename a device in the FRITZ!Box."""
        await self._async_write(self.client.rename, mac, name)

    async def async_set_internet(self, mac: str, allowed: bool) -> None:
        """Allow or block a device."""
        own_ips = {
            ip["address"]
            for adapter in await network.async_get_adapters(self.hass)
            for ip in adapter["ipv4"]
        }
        device = await self._async_write(
            self.client.set_internet, mac, allowed, own_ips
        )
        current = replace(
            self.data.get(mac, device), internet=device.internet, locked=device.locked
        )
        self.async_set_updated_data({**self.data, mac: current})

    async def async_wake(self, mac: str) -> None:
        """Wake a device."""
        await self.async_call(self.client.wake, mac)
