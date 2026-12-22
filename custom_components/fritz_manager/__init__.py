"""FRITZ! Manager: rename network devices and control their internet access."""

from __future__ import annotations

from homeassistant.const import (
    CONF_HOST,
    CONF_PASSWORD,
    CONF_SSL,
    CONF_USERNAME,
    Platform,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.storage import Store
from homeassistant.helpers.typing import ConfigType

from .api import FritzClient
from .const import DOMAIN
from .coordinator import FritzManagerConfigEntry, FritzManagerCoordinator
from .services import async_setup_services
from .web import FritzWeb

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)
PLATFORMS = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.EVENT,
    Platform.SELECT,
    Platform.SENSOR,
    Platform.SWITCH,
]


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the actions."""
    async_setup_services(hass)
    return True


async def async_setup_entry(
    hass: HomeAssistant, entry: FritzManagerConfigEntry
) -> bool:
    """Set up one FRITZ!Box."""
    login = (
        entry.data[CONF_HOST],
        entry.data[CONF_USERNAME],
        entry.data[CONF_PASSWORD],
        entry.data[CONF_SSL],
    )
    coordinator = FritzManagerCoordinator(hass, entry, FritzClient(*login))
    coordinator.web = FritzWeb(*login)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator

    box_device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, str(entry.unique_id))},
        manufacturer="FRITZ!",
        model=coordinator.box.model,
        name=f"{coordinator.box.model} Manager",
        sw_version=coordinator.box.version,
        configuration_url=f"http://{entry.data[CONF_HOST]}",
    )
    coordinator.box_device_id = box_device.id
    _async_clean_up(hass, coordinator)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


@callback
def _async_clean_up(hass: HomeAssistant, coordinator: FritzManagerCoordinator) -> None:
    """Remove what version 0.1.0 created for the FRITZ!Box itself."""
    registry = dr.async_get(hass)
    entry_id = coordinator.config_entry.entry_id
    for mac in filter(coordinator.is_box, coordinator.data):
        if device := registry.async_get_device_by_identifier(
            (DOMAIN, coordinator.device_key(mac)), entry_id
        ):
            registry.async_remove_device(device.id)


async def async_remove_entry(
    hass: HomeAssistant, entry: FritzManagerConfigEntry
) -> None:
    """Delete stored data together with the FRITZ!Box."""
    await Store(hass, 1, f"{DOMAIN}.{entry.entry_id}").async_remove()


async def async_unload_entry(
    hass: HomeAssistant, entry: FritzManagerConfigEntry
) -> bool:
    """Unload a FRITZ!Box."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_config_entry_device(
    hass: HomeAssistant, entry: FritzManagerConfigEntry, device: dr.DeviceEntry
) -> bool:
    """Let the user remove devices the FRITZ!Box no longer knows."""
    keys = {ident for domain, ident in device.identifiers if domain == DOMAIN}
    coordinator = entry.runtime_data
    known = {coordinator.device_key(mac) for mac in coordinator.data}
    return not keys & (known | {str(entry.unique_id)})
