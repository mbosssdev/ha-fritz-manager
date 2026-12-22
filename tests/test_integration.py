"""Tests against the fake FRITZ!Box."""

from fritzconnection.core.exceptions import FritzConnectionException
import pytest
from requests.exceptions import ConnectTimeout
import voluptuous as vol

from custom_components.fritz_manager.api import normalize_mac
from custom_components.fritz_manager.const import DOMAIN
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import Context
from homeassistant.exceptions import (
    HomeAssistantError,
    ServiceValidationError,
    Unauthorized,
)
from homeassistant.helpers import device_registry as dr, entity_registry as er

from .conftest import DATA, HA, LAMP, OLD, PLUG, host


def entity(hass, platform, key, mac):
    return er.async_get(hass).async_get_entity_id(
        platform, DOMAIN, f"SERIAL_{mac}_{key}"
    )


def device_id(hass, mac):
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    return (
        dr.async_get(hass)
        .async_get_device_by_identifier((DOMAIN, f"SERIAL_{mac}"), entry.entry_id)
        .id
    )


async def switch(hass, mac, on, **kwargs):
    await hass.services.async_call(
        "switch",
        "turn_on" if on else "turn_off",
        {"entity_id": entity(hass, "switch", "internet", mac)},
        blocking=True,
        **kwargs,
    )


def blocks(box):
    return [args for action, args in box.calls if action == "DisallowWANAccessByIP"]


async def test_states(hass, entry):
    assert hass.states.get(entity(hass, "switch", "internet", PLUG)).state == "on"
    lamp = hass.states.get(entity(hass, "switch", "internet", LAMP))
    assert (lamp.state, lamp.attributes["locked"]) == ("off", True)
    online = hass.states.get(entity(hass, "binary_sensor", "online", PLUG))
    assert online.state == "on"
    assert online.attributes["ip_address"] == "192.168.178.20"
    # Offline and never seen before: no entities.
    assert entity(hass, "switch", "internet", OLD) is None


async def test_block_and_allow(hass, entry, box):
    await switch(hass, PLUG, False)
    assert blocks(box) == [{"NewIPv4Address": "192.168.178.20", "NewDisallow": True}]
    assert hass.states.get(entity(hass, "switch", "internet", PLUG)).state == "off"
    await switch(hass, PLUG, True)
    assert hass.states.get(entity(hass, "switch", "internet", PLUG)).state == "on"


async def test_uses_current_ip(hass, entry, box):
    """The plug moved to a new address after the last poll."""
    box.get(PLUG)["IPAddress"] = "192.168.178.99"
    await switch(hass, PLUG, False)
    assert blocks(box)[0]["NewIPv4Address"] == "192.168.178.99"


async def test_shared_ip_is_refused(hass, entry, box):
    box.get(PLUG).update({"IPAddress": "192.168.178.21", "Active": 0})
    with pytest.raises(HomeAssistantError):
        await switch(hass, PLUG, False)
    assert not blocks(box)


async def test_home_assistant_cannot_be_blocked(hass, entry, box):
    with pytest.raises(HomeAssistantError):
        await switch(hass, HA, False)
    assert not blocks(box)


async def test_ineffective_change_is_reported(hass, entry, box):
    box.ignore = True
    with pytest.raises(HomeAssistantError):
        await switch(hass, LAMP, True)
    assert hass.states.get(entity(hass, "switch", "internet", LAMP)).state == "off"


async def test_non_admin_is_refused(
    hass, entry, box, hass_read_only_user, hass_admin_user
):
    user = hass_read_only_user
    user.mock_policy({"entities": True})
    context = Context(user_id=user.id)
    with pytest.raises(Unauthorized):
        await switch(hass, PLUG, False, context=context)
    for name, data in (
        ("rename_device", {"device_id": device_id(hass, PLUG), "name": "x"}),
        ("set_internet_access", {"device_id": device_id(hass, PLUG), "allowed": False}),
    ):
        with pytest.raises(Unauthorized):
            await hass.services.async_call(
                DOMAIN, name, data, blocking=True, context=context
            )
    assert not blocks(box)
    assert box.get(PLUG)["HostName"] == "ESP_1"
    await switch(hass, PLUG, False, context=Context(user_id=hass_admin_user.id))
    assert blocks(box)


async def test_rename(hass, entry, box):
    await hass.services.async_call(
        DOMAIN,
        "rename_device",
        {"device_id": device_id(hass, PLUG), "name": " Steckdose "},
        blocking=True,
    )
    assert box.get(PLUG)["HostName"] == "Steckdose"
    await entry.runtime_data.async_refresh()
    found = dr.async_get(hass).async_get(device_id(hass, PLUG))
    assert found.name == "Steckdose"
    with pytest.raises(vol.Invalid):
        await hass.services.async_call(
            DOMAIN, "rename_device", {"device_id": "x", "name": " "}, blocking=True
        )


async def test_bulk_block_changes_nothing_on_bad_device(hass, entry, box):
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN,
            "set_internet_access",
            {"device_id": [device_id(hass, PLUG), "nope"], "allowed": False},
            blocking=True,
        )
    assert not blocks(box)
    await hass.services.async_call(
        DOMAIN,
        "set_internet_access",
        {"device_id": device_id(hass, PLUG), "allowed": False},
        blocking=True,
    )
    assert len(blocks(box)) == 1


async def test_get_devices(hass, entry):
    result = await hass.services.async_call(
        DOMAIN, "get_devices", {}, blocking=True, return_response=True
    )
    assert {item["mac"] for item in result["devices"]} == {PLUG, LAMP, OLD, HA}


async def test_new_device_appears(hass, entry, box):
    mac = "AA:BB:CC:00:00:09"
    box.hosts.append(host(mac, "Neu", "192.168.178.30"))
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(entity(hass, "switch", "internet", mac)).state == "on"


async def test_confirmation_required(hass, entry, box):
    box.fail = FritzConnectionException("UPnPError: errorCode: 866 second factor")
    with pytest.raises(HomeAssistantError) as err:
        await hass.services.async_call(
            DOMAIN,
            "rename_device",
            {"device_id": device_id(hass, PLUG), "name": "x"},
            blocking=True,
        )
    assert err.value.translation_key == "confirmation_required"


async def test_offline_box_and_recovery(hass, entry, box):
    box.fail = ConnectTimeout()
    await entry.runtime_data.async_refresh()
    name = entity(hass, "switch", "internet", PLUG)
    assert hass.states.get(name).state == "unavailable"
    box.fail = None
    await entry.runtime_data.async_refresh()
    assert hass.states.get(name).state == "on"


async def test_unload_and_reload(hass, entry):
    assert await hass.config_entries.async_reload(entry.entry_id)
    assert entry.state is ConfigEntryState.LOADED
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_config_flow(hass, box, auth_error):
    flow = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    for failure, message in (
        (auth_error, "invalid_auth"),
        (ConnectTimeout(), "cannot_connect"),
    ):
        box.fail = failure
        flow = await hass.config_entries.flow.async_configure(flow["flow_id"], DATA)
        assert flow["errors"] == {"base": message}
    box.fail = None
    flow = await hass.config_entries.flow.async_configure(flow["flow_id"], DATA)
    assert flow["type"] == "create_entry"
    assert flow["result"].unique_id == "SERIAL"


async def test_reauth(hass, entry, box, auth_error):
    box.fail = auth_error
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    flow = hass.config_entries.flow.async_progress()[0]
    assert flow["step_id"] == "reauth_confirm"
    box.fail = None
    result = await hass.config_entries.flow.async_configure(
        flow["flow_id"], {"username": "ha", "password": "new"}
    )
    assert result["reason"] == "reauth_successful"
    assert entry.data["password"] == "new"
    await hass.async_block_till_done()


def test_normalize_mac():
    assert normalize_mac("aa-bb-cc-00-00-01") == PLUG
    with pytest.raises(ValueError):
        normalize_mac("nope")
