"""Polls the FRITZ!Box and carries out changes."""

from __future__ import annotations

import logging

from homeassistant.components import network
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import (
    BoxInfo,
    FritzClient,
    FritzManagerAuthError,
    FritzManagerConfirmationError,
    FritzManagerError,
    NetworkDevice,
)
from .const import DOMAIN, SCAN_INTERVAL

_LOGGER = logging.getLogger(__name__)

type FritzManagerConfigEntry = ConfigEntry[FritzManagerCoordinator]


class FritzManagerCoordinator(DataUpdateCoordinator[dict[str, NetworkDevice]]):
    """Holds the device list of one FRITZ!Box."""

    config_entry: FritzManagerConfigEntry
    box: BoxInfo
    box_device_id: str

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

    async def _async_setup(self) -> None:
        self.box = await self._async_read(self.client.get_info)

    async def _async_update_data(self) -> dict[str, NetworkDevice]:
        devices = await self._async_read(self.client.get_devices)
        self._sync_names(devices)
        return devices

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
            result = await self.hass.async_add_executor_job(func, *args)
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
        finally:
            await self.async_request_refresh()
        return result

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
        self.async_set_updated_data({**self.data, mac: device})
