"""Tests for the web interface, with a fake that checks the login itself."""

from urllib.parse import parse_qs

import pytest
import requests

from custom_components.fritz_manager.api import (
    FritzManagerAuthError,
    FritzManagerError,
)
from custom_components.fritz_manager.const import DOMAIN
from custom_components.fritz_manager.web import FritzWeb, mask, solve_challenge
from homeassistant.core import Context
from homeassistant.exceptions import Unauthorized

from .conftest import PLUG

BASE = "https://192.168.178.1"
SID = "abcdef0123456789"
CHALLENGE = "2$1000$5a1711$200$5a1722"


@pytest.fixture
def pages(requests_mock):
    seen = []

    def state(sid=SID, block=0):
        return (
            f"<SessionInfo><SID>{sid}</SID><Challenge>{CHALLENGE}</Challenge>"
            f"<BlockTime>{block}</BlockTime></SessionInfo>"
        )

    def login(request, context):
        data = {key: value[0] for key, value in parse_qs(request.text).items()}
        seen.append(data)
        if "logout" in data:
            return state("0" * 16)
        good = data["response"] == solve_challenge(CHALLENGE, "pw")
        return state(SID if good and data["username"] == "ha" else "0" * 16)

    def data_lua(request, context):
        data = {key: value[0] for key, value in parse_qs(request.text).items()}
        seen.append(data)
        assert data["sid"] == SID
        if data["page"] == "netDev":
            listing = {
                "active": [{"UID": "landevice1", "mac": PLUG.lower(), "name": "x"}],
                "passive": [{"UID": "landevice2", "mac": "", "name": "VPN"}],
            }
            return {"pid": "netDev", "sid": SID, "data": listing}
        assert data["dev"] == "landevice1"
        return {"data": {"vars": {"dev": {"ip": "1.2.3.4", "wpa_key": "geheim"}}}}

    requests_mock.get(f"{BASE}/login_sid.lua", text=state("0" * 16))
    requests_mock.post(f"{BASE}/login_sid.lua", text=login)
    requests_mock.post(f"{BASE}/data.lua", json=data_lua)
    requests_mock.seen = seen
    requests_mock.state = state
    return requests_mock


def web(password="pw"):
    return FritzWeb("192.168.178.1", "ha", password, True)


def test_challenge():
    """Example from the documentation of the FRITZ!Box login."""
    assert (
        solve_challenge("2$10000$5A1711$2000$5A1722", "1example!")
        == "5A1722$1798a1672bca7c6463d6b245f82b53703b0f50813401b03e4045a5861e689adb"
    )
    assert (
        solve_challenge("1234567z", "äbc")
        == "1234567z-9e224a41eeefa284df7bb0f26c2913e2"
    )


def test_form_and_logout(pages):
    assert web().read_device_form(PLUG) == {
        "uid": "landevice1",
        "form": {"vars": {"dev": {"ip": "1.2.3.4", "wpa_key": "***"}}},
    }
    assert pages.seen[-1] == {"logout": "1", "sid": SID}
    assert all("pw" not in item.values() for item in pages.seen)


def test_unknown_device_still_logs_out(pages):
    with pytest.raises(FritzManagerError):
        web().read_device_form("AA:BB:CC:00:00:99")
    assert "logout" in pages.seen[-1]


def test_wrong_password(pages):
    with pytest.raises(FritzManagerAuthError):
        web("falsch").read_device_list()


def test_locked_login_is_not_retried(pages):
    pages.get(f"{BASE}/login_sid.lua", text=pages.state("0" * 16, 30))
    with pytest.raises(FritzManagerError, match="30 seconds"):
        web().read_device_list()
    assert not pages.seen


def test_errors_do_not_leak_the_session(pages):
    pages.post(f"{BASE}/data.lua", exc=requests.ConnectTimeout(SID))
    with pytest.raises(FritzManagerError) as err:
        web().read_device_list()
    assert SID not in str(err.value)
    pages.post(f"{BASE}/data.lua", text="<html>")
    with pytest.raises(FritzManagerError):
        web().read_device_list()


def test_only_listed_pages():
    with pytest.raises(FritzManagerError):
        web()._page(None, SID, "sysSave")


def test_mask_keeps_numbers():
    assert mask({"a": [{"password": "x", "keys": 3}]}) == {
        "a": [{"password": "***", "keys": 3}]
    }


async def test_action(hass, entry, pages, hass_read_only_user):
    async def call(data, **kwargs):
        return await hass.services.async_call(
            DOMAIN, "read_web", data, blocking=True, return_response=True, **kwargs
        )

    assert (await call({}))["active"][0]["UID"] == "landevice1"
    assert (await call({"mac_address": PLUG.lower()}))["uid"] == "landevice1"
    with pytest.raises(Unauthorized):
        await call({}, context=Context(user_id=hass_read_only_user.id))
