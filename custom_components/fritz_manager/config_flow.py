"""Setup through the user interface."""

from __future__ import annotations

from collections.abc import Mapping
import logging
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_SSL, CONF_USERNAME
from homeassistant.helpers.selector import (
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .api import BoxInfo, FritzClient, FritzManagerAuthError, FritzManagerError
from .const import DEFAULT_HOST, DOMAIN

_LOGGER = logging.getLogger(__name__)

PASSWORD = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))
USER_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_HOST, default=DEFAULT_HOST): str,
        vol.Required(CONF_USERNAME): str,
        vol.Required(CONF_PASSWORD): PASSWORD,
        vol.Required(CONF_SSL, default=True): bool,
    }
)
REAUTH_SCHEMA = vol.Schema(
    {vol.Required(CONF_USERNAME): str, vol.Required(CONF_PASSWORD): PASSWORD}
)


def _probe(data: Mapping[str, Any]) -> BoxInfo:
    """Log in and read the device list once, so missing rights show up now."""
    client = FritzClient(
        data[CONF_HOST], data[CONF_USERNAME], data[CONF_PASSWORD], data[CONF_SSL]
    )
    info = client.get_info()
    client.get_devices()
    return info


class FritzManagerConfigFlow(ConfigFlow, domain=DOMAIN):
    """Ask for address and login."""

    VERSION = 1

    async def _async_check(
        self, data: Mapping[str, Any], errors: dict[str, str]
    ) -> BoxInfo | None:
        try:
            return await self.hass.async_add_executor_job(_probe, data)
        except FritzManagerAuthError:
            errors["base"] = "invalid_auth"
        except FritzManagerError:
            errors["base"] = "cannot_connect"
        except Exception:
            _LOGGER.exception("Unexpected error during setup")
            errors["base"] = "unknown"
        return None

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle the first form."""
        errors: dict[str, str] = {}
        if user_input is not None and (
            info := await self._async_check(user_input, errors)
        ):
            await self.async_set_unique_id(info.serial)
            self._abort_if_unique_id_configured()
            return self.async_create_entry(title=info.model, data=user_input)
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(USER_SCHEMA, user_input),
            errors=errors,
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """The login stopped working."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the login again."""
        errors: dict[str, str] = {}
        entry = self._get_reauth_entry()
        if user_input is not None and (
            info := await self._async_check({**entry.data, **user_input}, errors)
        ):
            await self.async_set_unique_id(info.serial)
            self._abort_if_unique_id_mismatch(reason="wrong_device")
            return self.async_update_reload_and_abort(entry, data_updates=user_input)
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=self.add_suggested_values_to_schema(
                REAUTH_SCHEMA, {CONF_USERNAME: entry.data[CONF_USERNAME]}
            ),
            errors=errors,
        )
