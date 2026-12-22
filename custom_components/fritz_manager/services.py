"""Actions of FRITZ! Manager; all of them are for administrators only."""

from __future__ import annotations

from dataclasses import asdict

import voluptuous as vol
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import ATTR_DEVICE_ID, ATTR_NAME
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
    callback,
)
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.service import async_register_admin_service

from .api import MAX_NAME_LENGTH, normalize_mac
from .const import DOMAIN
from .coordinator import FritzManagerCoordinator

ATTR_ALLOWED = "allowed"
ATTR_ACTION = "action"
ATTR_ARGUMENTS = "arguments"
ATTR_DAYS = "days"
ATTR_SERVICE = "service"
ATTR_MAC = "mac_address"


def _coordinators(hass: HomeAssistant) -> list[FritzManagerCoordinator]:
    return [
        entry.runtime_data
        for entry in hass.config_entries.async_entries(DOMAIN)
        if entry.state is ConfigEntryState.LOADED
    ]


def _resolve(
    hass: HomeAssistant, device_id: str
) -> tuple[FritzManagerCoordinator, str]:
    """Find the FRITZ!Box and the MAC address behind a Home Assistant device."""
    if device := dr.async_get(hass).async_get(device_id):
        for coordinator in _coordinators(hass):
            for mac in coordinator.data:
                if (DOMAIN, coordinator.device_key(mac)) in device.identifiers:
                    return coordinator, mac
    raise ServiceValidationError(
        translation_domain=DOMAIN, translation_key="unknown_device"
    )


def _first(hass: HomeAssistant) -> FritzManagerCoordinator:
    if coordinators := _coordinators(hass):
        return coordinators[0]
    raise ServiceValidationError(translation_domain=DOMAIN, translation_key="no_box")


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    """Register the actions."""

    async def rename_device(call: ServiceCall) -> None:
        coordinator, mac = _resolve(hass, call.data[ATTR_DEVICE_ID])
        await coordinator.async_rename(mac, call.data[ATTR_NAME])

    async def set_internet_access(call: ServiceCall) -> None:
        # Resolve everything first, so a wrong device changes nothing at all.
        targets = [_resolve(hass, item) for item in call.data[ATTR_DEVICE_ID]]
        for coordinator, mac in targets:
            await coordinator.async_set_internet(mac, call.data[ATTR_ALLOWED])

    async def get_devices(call: ServiceCall) -> ServiceResponse:
        return {
            "devices": [
                asdict(device)
                for coordinator in _coordinators(hass)
                for device in coordinator.data.values()
            ]
        }

    async def get_calls(call: ServiceCall) -> ServiceResponse:
        box = _first(hass)
        return {
            "calls": await box.async_call(box.client.get_calls, call.data[ATTR_DAYS])
        }

    async def get_capabilities(call: ServiceCall) -> ServiceResponse:
        box = _first(hass)
        return {"services": await box.async_call(box.client.get_capabilities)}

    async def read(call: ServiceCall) -> ServiceResponse:
        box = _first(hass)
        return {
            "result": await box.async_call(
                box.client.read,
                call.data[ATTR_SERVICE],
                call.data[ATTR_ACTION],
                call.data[ATTR_ARGUMENTS],
            )
        }

    async def read_web(call: ServiceCall) -> ServiceResponse:
        box = _first(hass)
        if mac := call.data.get(ATTR_MAC):
            return await box.async_call(box.web.read_device_form, mac)
        return await box.async_call(box.web.read_device_list)

    async_register_admin_service(
        hass,
        DOMAIN,
        "read_web",
        read_web,
        vol.Schema({vol.Optional(ATTR_MAC): vol.All(cv.string, normalize_mac)}),
        supports_response=SupportsResponse.ONLY,
    )
    async_register_admin_service(
        hass,
        DOMAIN,
        "rename_device",
        rename_device,
        vol.Schema(
            {
                vol.Required(ATTR_DEVICE_ID): cv.string,
                vol.Required(ATTR_NAME): vol.All(
                    cv.string, vol.Strip, vol.Length(min=1, max=MAX_NAME_LENGTH)
                ),
            }
        ),
    )
    async_register_admin_service(
        hass,
        DOMAIN,
        "set_internet_access",
        set_internet_access,
        vol.Schema(
            {
                vol.Required(ATTR_DEVICE_ID): vol.All(
                    cv.ensure_list, vol.Length(min=1), [cv.string]
                ),
                vol.Required(ATTR_ALLOWED): cv.boolean,
            }
        ),
    )
    async_register_admin_service(
        hass,
        DOMAIN,
        "get_devices",
        get_devices,
        vol.Schema({}),
        supports_response=SupportsResponse.ONLY,
    )
    async_register_admin_service(
        hass,
        DOMAIN,
        "get_calls",
        get_calls,
        vol.Schema(
            {
                vol.Optional(ATTR_DAYS, default=7): vol.All(
                    vol.Coerce(int), vol.Range(min=1, max=999)
                )
            }
        ),
        supports_response=SupportsResponse.ONLY,
    )
    async_register_admin_service(
        hass,
        DOMAIN,
        "get_capabilities",
        get_capabilities,
        vol.Schema({}),
        supports_response=SupportsResponse.ONLY,
    )
    async_register_admin_service(
        hass,
        DOMAIN,
        "read",
        read,
        vol.Schema(
            {
                vol.Required(ATTR_SERVICE): cv.string,
                vol.Required(ATTR_ACTION): cv.string,
                vol.Optional(ATTR_ARGUMENTS, default=dict): dict,
            }
        ),
        supports_response=SupportsResponse.ONLY,
    )
