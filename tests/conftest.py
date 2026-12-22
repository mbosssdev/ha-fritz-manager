"""A fake FRITZ!Box behind the real fritzconnection host code."""

from unittest.mock import MagicMock, patch
from xml.etree import ElementTree as ET

from fritzconnection.core.exceptions import FritzAuthorizationError, FritzServiceError
import pytest

from custom_components.fritz_manager.const import DOMAIN
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

DATA = {"host": "192.168.178.1", "username": "ha", "password": "pw", "ssl": True}
PLUG, LAMP, OLD, HA, BOX, SWITCH = (f"AA:BB:CC:00:00:0{i}" for i in range(1, 7))
SERIAL = "AABBCC000005"
MESH = {
    "nodes": [
        {
            "device_name": "fritz.box",
            "is_meshed": True,
            "node_interfaces": [{"uid": "ap", "ssid": "Heim"}],
        },
        {
            "device_name": "ESP_1",
            "is_meshed": False,
            "node_interfaces": [
                {
                    "mac_address": PLUG,
                    "node_links": [
                        {"state": "CONNECTED", "node_interface_1_uid": "ap"}
                    ],
                }
            ],
        },
    ]
}


def host(mac, name, ip, active=1, disallow=0, access="granted"):
    return {
        "MACAddress": mac,
        "HostName": name,
        "IPAddress": ip,
        "Active": active,
        "InterfaceType": "802.11",
        "X_AVM-DE_Disallow": disallow,
        "X_AVM-DE_WANAccess": access,
        "X_AVM-DE_Guest": 0,
    }


class FakeBox:
    address, port = "https://box", 49443

    @property
    def session(self):
        response = MagicMock(ok=True)
        response.json.return_value = MESH
        session = MagicMock()
        session.get.return_value.__enter__.return_value = response
        return session

    def __init__(self):
        self.calls, self.fail, self.ignore = [], None, False
        self.hosts = [
            host(PLUG, "ESP_1", "192.168.178.20"),
            host(LAMP, "Lampe", "192.168.178.21", disallow=1, access="denied"),
            host(OLD, "Alt", "192.168.178.22", active=0, access="unknown"),
            host(HA, "homeassistant", "192.168.178.67"),
            host("", "VPN", "192.168.178.201"),
            host(BOX, "fritz.box", "192.168.178.1"),
            host(SWITCH, "Switch", ""),
        ]
        self.hosts[3]["InterfaceType"] = "Ethernet"
        self.hosts[0]["X_AVM-DE_Speed"] = 72
        self.calls_allowed = True
        today = dt_util.now().strftime("%d.%m.%y 08:00")
        self.call_list = [
            {"Type": "2", "Caller": "0660", "Name": "Tante", "Date": today},
            {"Type": "1", "Caller": "0670", "Date": today, "Duration": "0:02"},
            {"Type": "2", "Caller": "0660", "Date": "01.01.20 08:00"},
        ]

    def get(self, mac):
        return next(h for h in self.hosts if h["MACAddress"] == mac)

    def call_action(self, service, action, *, arguments=None, **kwargs):
        args = arguments or kwargs
        self.calls.append((action, args))
        if self.fail:
            raise self.fail
        if service.startswith("WLANConfiguration"):
            if service.endswith("2"):
                raise FritzServiceError("no 5 GHz")
            return {"NewEnable": True, "NewChannel": 6, "NewKeyPassphrase": "geheim"}
        if action == "GetCallList":
            if not self.calls_allowed:
                raise FritzAuthorizationError("no call list")
            return {"NewCallListURL": "http://box/calls?sid=1"}
        if action == "X_AVM-DE_GetMeshListPath":
            return {"NewX_AVM-DE_MeshListPath": "/mesh"}
        if action == "X_AVM-DE_WakeOnLANByMACAddress":
            return {}
        if action == "GetInfo":
            return {
                "NewSerialNumber": SERIAL,
                "NewModelName": "FRITZ!Box 6660 Cable",
                "NewSoftwareVersion": "8.51",
            }
        if action == "X_AVM-DE_GetHostListPath":
            return {"NewX_AVM-DE_HostListPath": "/list"}
        if action == "X_AVM-DE_SetHostNameByMACAddress":
            self.get(args["NewMACAddress"])["HostName"] = args["NewHostName"]
            return {}
        assert action == "DisallowWANAccessByIP"
        if not self.ignore:
            for item in self.hosts:
                if item["IPAddress"] == args["NewIPv4Address"]:
                    item["X_AVM-DE_Disallow"] = int(args["NewDisallow"])
                    item["X_AVM-DE_WANAccess"] = (
                        "denied" if args["NewDisallow"] else "granted"
                    )
        return {}

    def call_xml(self, *_, **__):
        root = ET.Element("root")
        for item in self.call_list:
            node = ET.SubElement(root, "Call")
            for key, value in item.items():
                ET.SubElement(node, key).text = value
        return root

    def xml(self, **_):
        root = ET.Element("List")
        for index, item in enumerate(self.hosts):
            node = ET.SubElement(root, "Item")
            for key, value in {"Index": index, **item}.items():
                ET.SubElement(node, key).text = str(value)
        return root


@pytest.fixture(autouse=True)
def _custom(enable_custom_integrations):
    return


@pytest.fixture
def box():
    fake = FakeBox()
    base = "custom_components.fritz_manager"
    adapters = [{"ipv4": [{"address": "192.168.178.67"}]}]
    with (
        patch(f"{base}.api.FritzConnection", return_value=fake),
        patch("fritzconnection.lib.fritzhosts.get_xml_root", fake.xml),
        patch("fritzconnection.lib.fritzcall.get_xml_root", fake.call_xml),
        patch(f"{base}.api.CONFIRM_DELAYS", (0, 0)),
        patch(f"{base}.coordinator.network.async_get_adapters", return_value=adapters),
    ):
        yield fake


@pytest.fixture
async def entry(hass, box):
    item = MockConfigEntry(domain=DOMAIN, data=DATA, unique_id=SERIAL)
    item.add_to_hass(hass)
    assert await hass.config_entries.async_setup(item.entry_id)
    await hass.async_block_till_done()
    return item


@pytest.fixture
def auth_error():
    return FritzAuthorizationError("nope")
