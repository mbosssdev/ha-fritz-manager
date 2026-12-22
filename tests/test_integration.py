"""Tests against the fake FRITZ!Box."""

from types import SimpleNamespace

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

from pytest_homeassistant_custom_component.common import MockConfigEntry

from .conftest import BOX, DATA, HA, LAMP, OLD, PLUG, SERIAL, SWITCH, host


def entity(hass, platform, key, mac):
    return er.async_get(hass).async_get_entity_id(
        platform, DOMAIN, f"{SERIAL}_{mac}_{key}"
    )


def device_id(hass, mac):
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    return (
        dr.async_get(hass)
        .async_get_device_by_identifier((DOMAIN, f"{SERIAL}_{mac}"), entry.entry_id)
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
    assert {item["mac"] for item in result["devices"]} == {
        PLUG,
        LAMP,
        OLD,
        HA,
        BOX,
        SWITCH,
    }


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
    assert flow["result"].unique_id == SERIAL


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


def box_state(hass, platform, key):
    name = er.async_get(hass).async_get_entity_id(platform, DOMAIN, f"{SERIAL}_{key}")
    return hass.states.get(name) if name else None


async def respond(hass, service, data=None):
    return await hass.services.async_call(
        DOMAIN, service, data or {}, blocking=True, return_response=True
    )


async def test_box_sensors(hass, entry):
    assert box_state(hass, "sensor", "devices_online").state == "4"
    blocked = box_state(hass, "sensor", "devices_blocked")
    assert (blocked.state, blocked.attributes["devices"]) == ("1", ["Lampe"])
    assert box_state(hass, "sensor", "wifi_channel_1").state == "6"
    assert box_state(hass, "sensor", "wifi_channel_2") is None
    assert box_state(hass, "sensor", "missed_calls").state == "1"


async def test_no_call_permission_is_fine(hass, box):
    box.calls_allowed = False
    item = MockConfigEntry(domain=DOMAIN, data=DATA, unique_id=SERIAL)
    item.add_to_hass(hass)
    assert await hass.config_entries.async_setup(item.entry_id)
    await hass.async_block_till_done()
    assert box_state(hass, "sensor", "missed_calls") is None
    assert not hass.config_entries.flow.async_progress()
    with pytest.raises(HomeAssistantError):
        await respond(hass, "get_calls")


async def test_unwanted_entities(hass, entry):
    registry = er.async_get(hass)
    assert entity(hass, "binary_sensor", "online", BOX) is None
    assert entity(hass, "switch", "internet", SWITCH) is None
    internet = registry.async_get(entity(hass, "switch", "internet", PLUG))
    assert internet.entity_category == "config"
    assert registry.async_get(entity(hass, "sensor", "speed", PLUG)).disabled


async def test_old_box_device_is_removed(hass, box):
    item = MockConfigEntry(domain=DOMAIN, data=DATA, unique_id=SERIAL)
    item.add_to_hass(hass)
    registry = dr.async_get(hass)
    old = registry.async_get_or_create(
        config_entry_id=item.entry_id, identifiers={(DOMAIN, f"{SERIAL}_{BOX}")}
    )
    assert await hass.config_entries.async_setup(item.entry_id)
    assert registry.async_get(old.id) is None


async def test_mesh(hass, entry, box):
    name = entity(hass, "binary_sensor", "online", PLUG)
    assert hass.states.get(name).attributes["connected_to"] == "fritz.box"
    assert hass.states.get(name).attributes["ssid"] == "Heim"
    await switch(hass, PLUG, False)
    assert hass.states.get(name).attributes["ssid"] == "Heim"


async def test_wake(hass, entry, box):
    assert entity(hass, "button", "wake", PLUG) is None
    await hass.services.async_call(
        "button",
        "press",
        {"entity_id": entity(hass, "button", "wake", HA)},
        blocking=True,
    )
    assert ("X_AVM-DE_WakeOnLANByMACAddress", {"NewMACAddress": HA}) in box.calls


async def test_new_device_event_fires_once(hass, entry, box):
    assert box_state(hass, "event", "new_device").state == "unknown"
    box.hosts.append(host("AA:BB:CC:00:00:09", "Neu", "192.168.178.30"))
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    first = box_state(hass, "event", "new_device")
    assert first.attributes["name"] == "Neu"
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    seen = []
    entry.runtime_data.async_listen_new_device(seen.append)
    await entry.runtime_data.async_refresh()
    assert not seen
    box.hosts.append(host("AA:BB:CC:00:00:0A", "Noch eins", "192.168.178.31"))
    await entry.runtime_data.async_refresh()
    assert [item.name for item in seen] == ["Noch eins"]


async def test_calls(hass, entry):
    calls = (await respond(hass, "get_calls", {"days": 5}))["calls"]
    assert calls[0]["name"] == "Tante"
    assert calls[1]["duration"] == 120


async def test_read(hass, entry, box):
    data = {"service": "WLANConfiguration1", "action": "GetInfo"}
    assert (await respond(hass, "read", data))["result"] == {
        "NewEnable": True,
        "NewChannel": 6,
        "NewKeyPassphrase": "***",
    }
    before = len(box.calls)
    for action in ("SetEnable", "Reboot", "X_AVM-DE_SetFoo", "FactoryReset"):
        with pytest.raises(HomeAssistantError):
            await respond(hass, "read", {"service": "X1", "action": action})
    assert len(box.calls) == before


async def test_new_actions_need_admin(hass, entry, hass_read_only_user):
    for name, data in (
        ("get_calls", {}),
        ("get_capabilities", {}),
        ("read", {"service": "DeviceInfo1", "action": "GetInfo"}),
    ):
        with pytest.raises(Unauthorized):
            await hass.services.async_call(
                DOMAIN,
                name,
                data,
                blocking=True,
                return_response=True,
                context=Context(user_id=hass_read_only_user.id),
            )


async def test_capabilities(hass, entry, box):
    def argument(name, direction):
        return SimpleNamespace(name=name, direction=direction)

    action = SimpleNamespace(
        arguments={
            "NewIndex": argument("NewIndex", "in"),
            "NewName": argument("NewName", "out"),
        }
    )
    box.services = {"X1": SimpleNamespace(actions={"GetInfo": action})}
    result = await respond(hass, "get_capabilities")
    assert result == {"services": {"X1": {"GetInfo": ["NewIndex"]}}}


async def choose(hass, mac, option, **kwargs):
    await hass.services.async_call(
        "select",
        "select_option",
        {"entity_id": entity(hass, "select", "profile", mac), "option": option},
        blocking=True,
        **kwargs,
    )


async def test_profile(hass, entry, box, hass_read_only_user):
    name = entity(hass, "select", "profile", PLUG)
    state = hass.states.get(name)
    assert state.state == "Standard"
    assert state.attributes["options"] == ["Standard", "Unbeschränkt", "Kein Internet"]
    hass_read_only_user.mock_policy({"entities": True})
    with pytest.raises(Unauthorized):
        await choose(
            hass, PLUG, "Kein Internet", context=Context(user_id=hass_read_only_user.id)
        )
    with pytest.raises(HomeAssistantError):
        await choose(hass, HA, "Kein Internet")
    assert box.get(HA)["X_AVM-DE_FilterProfileID"] == "filtprof1"
    await choose(hass, PLUG, "Kein Internet")
    assert box.get(PLUG)["X_AVM-DE_FilterProfileID"] == "filtprof4262"
    assert hass.states.get(name).state == "Kein Internet"
    box.ignore = True
    with pytest.raises(HomeAssistantError):
        await choose(hass, PLUG, "Standard")


@pytest.mark.parametrize(
    ("key", "check"),
    [
        ("alarm_1", lambda box: box.alarms == [False, True, False]),
        ("server_smb", lambda box: box.storage["NewSMBEnable"]),
    ],
)
async def test_box_switches(hass, entry, box, hass_read_only_user, key, check):
    state = box_state(hass, "switch", key)
    assert state.state == "off"
    hass_read_only_user.mock_policy({"entities": True})
    data = {"entity_id": state.entity_id}
    with pytest.raises(Unauthorized):
        await hass.services.async_call(
            "switch",
            "turn_on",
            data,
            blocking=True,
            context=Context(user_id=hass_read_only_user.id),
        )
    assert not check(box)
    await hass.services.async_call("switch", "turn_on", data, blocking=True)
    assert check(box)
    await entry.runtime_data.async_refresh()
    assert box_state(hass, "switch", key).state == "on"


async def test_priority(hass, entry, box):
    name = entity(hass, "switch", "priority", PLUG)
    assert er.async_get(hass).async_get(name).disabled
    await entry.runtime_data.async_set_priority(PLUG, True)
    assert entry.runtime_data.data[PLUG].priority is True


async def test_alarm_details(hass, entry):
    assert box_state(hass, "switch", "alarm_0").attributes["time"] == "08:30"
