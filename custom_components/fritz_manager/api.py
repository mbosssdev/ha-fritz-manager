"""Small synchronous client for the FRITZ!Box TR-064 interface.

Writing is limited to hosts (name, internet access, profile, priority, waking),
alarm clocks and the file servers in the home network.
Everything else only reads. Every method blocks: run it in an executor thread.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import date
from threading import Lock
from typing import Any
from xml.etree import ElementTree

from fritzconnection import FritzConnection
from fritzconnection.core.exceptions import (
    FritzAuthorizationError,
    FritzConnectionException,
    FritzSecurityError,
)
from fritzconnection.lib.fritzcall import FritzCall
from fritzconnection.lib.fritzhosts import FritzHosts
from requests.exceptions import RequestException

TIMEOUT = 15
MAX_NAME_LENGTH = 63
# The box may need a moment until its host list shows a change.
CONFIRM_DELAYS = (0, 1, 2)
MISSED_CALL = 2
ALARM_CLOCKS = 3
# The FRITZ!Box leaves the name of its built-in profiles empty.
PROFILE_NAMES = {"Standard": "Standard", "Unrestricted": "Unbeschränkt"}
SERVERS = {
    "ftp": ("SetFTPServer", "NewFTPEnable"),
    "smb": ("SetSMBServer", "NewSMBEnable"),
}

PROTECTED = "This is Home Assistant itself; blocking it would cut you off"

READ_ACTION = re.compile(r"^(X_[^_]+_)?Get")
SECRET = re.compile(r"pass|key|sid$|secret|token|pin$|psk|url|path|user", re.IGNORECASE)


class FritzManagerError(Exception):
    """The FRITZ!Box could not be reached or refused a request."""


class FritzManagerAuthError(FritzManagerError):
    """Wrong login or missing permission."""


class FritzManagerConfirmationError(FritzManagerError):
    """The FRITZ!Box wants the change confirmed on the device itself."""


@dataclass(frozen=True, slots=True)
class BoxInfo:
    """Identity of the FRITZ!Box."""

    serial: str
    model: str
    version: str


@dataclass(frozen=True, slots=True)
class NetworkDevice:
    """A device known to the FRITZ!Box."""

    mac: str
    name: str
    ip: str
    active: bool
    connection: str
    guest: bool
    # Effective access: True allowed, False blocked, None not reported.
    internet: bool | None
    # Blocked individually. A profile can block a device that is not.
    locked: bool | None
    # Link speed in Mbit/s, and the access point or switch in between.
    speed: int | None = None
    connected_to: str | None = None
    ssid: str | None = None
    profile: str | None = None
    priority: bool | None = None


@dataclass(frozen=True, slots=True)
class AlarmClock:
    """An alarm clock that rings a phone."""

    enabled: bool
    name: str
    time: str
    weekdays: str
    phone: str


@dataclass(frozen=True, slots=True)
class BoxExtras:
    """Slowly changing values. None means unsupported or not permitted."""

    channels: dict[int, int]
    missed_calls: int | None
    profiles: dict[str, str]
    alarms: dict[int, AlarmClock]
    servers: dict[str, bool]


def normalize_mac(value: str) -> str:
    """Return a MAC address as AA:BB:CC:DD:EE:FF, or raise ValueError."""
    digits = "".join(c for c in value if c not in ":-. ").upper()
    if len(digits) != 12 or any(c not in "0123456789ABCDEF" for c in digits):
        raise ValueError(f"Invalid MAC address: {value}")
    return ":".join(digits[i : i + 2] for i in range(0, 12, 2))


def parse_device(raw: dict[str, Any]) -> NetworkDevice | None:
    """Convert one entry of the host list; None when it has no usable MAC."""
    try:
        mac = normalize_mac(raw.get("MACAddress") or "")
    except ValueError:
        return None
    access = str(raw.get("X_AVM-DE_WANAccess") or "").lower()
    internet = True if "granted" in access else False if "denied" in access else None
    return NetworkDevice(
        mac=mac,
        name=raw.get("HostName") or mac,
        ip=raw.get("IPAddress") or "",
        active=bool(raw.get("Active")),
        connection=raw.get("InterfaceType") or "",
        guest=bool(raw.get("X_AVM-DE_Guest")),
        internet=internet,
        locked=raw.get("X_AVM-DE_Disallow"),
        speed=raw.get("X_AVM-DE_Speed") or None,
        profile=raw.get("X_AVM-DE_FilterProfileID") or None,
        priority=None
        if raw.get("X_AVM-DE_Priority") is None
        else str(raw["X_AVM-DE_Priority"]) in ("1", "True"),
    )


def parse_profiles(xml: str) -> dict[str, str]:
    """Return the names of the access profiles by ID, without the guest one."""
    result = {}
    for item in ElementTree.fromstring(xml.strip()).iter("FilterProfile"):
        kind = item.findtext("FilterProfileType") or ""
        profile_id = item.findtext("FilterProfileID")
        if not profile_id or kind == "Guest":
            continue
        name = item.findtext("Name") or PROFILE_NAMES.get(kind, kind or profile_id)
        if name in result.values():
            name = f"{name} ({profile_id})"
        result[profile_id] = name
    return result


def parse_mesh(topology: dict[str, Any]) -> dict[str, tuple[str, str | None]]:
    """Return the mesh node and Wi-Fi name every client is connected to."""
    nodes = topology.get("nodes") or []
    uplinks = {
        interface.get("uid"): (node.get("device_name"), interface.get("ssid") or None)
        for node in nodes
        if node.get("is_meshed")
        for interface in node.get("node_interfaces") or []
    }
    result = {}
    for node in nodes:
        if node.get("is_meshed"):
            continue
        for interface in node.get("node_interfaces") or []:
            for link in interface.get("node_links") or []:
                uplink = uplinks.get(link.get("node_interface_1_uid"))
                if link.get("state") != "CONNECTED" or not uplink or not uplink[0]:
                    continue
                try:
                    result[normalize_mac(interface.get("mac_address") or "")] = uplink
                except ValueError:
                    continue
    return result


@contextmanager
def _translate_errors() -> Iterator[None]:
    """Turn library errors into ours, without passing on URLs or logins."""
    try:
        yield
    except (FritzAuthorizationError, FritzSecurityError):
        raise FritzManagerAuthError("Login or permission refused") from None
    except FritzConnectionException as err:
        # 866: second factor required, 867/868: blocked or busy confirming.
        if any(code in str(err) for code in ("866", "867", "868")):
            raise FritzManagerConfirmationError("Confirmation required") from None
        raise FritzManagerError(f"Request refused ({type(err).__name__})") from None
    except (RequestException, OSError) as err:
        raise FritzManagerError(f"Not reachable ({type(err).__name__})") from None


class FritzClient:
    """Access to one FRITZ!Box."""

    def __init__(self, host: str, username: str, password: str, use_tls: bool) -> None:
        """Store the login; nothing is sent yet."""
        self._args = {
            "address": host,
            "user": username,
            "password": password,
            "use_tls": use_tls,
            "timeout": TIMEOUT,
            "redact_debug_log": True,
        }
        self._connection: FritzConnection | None = None
        self._lock = Lock()

    def _connect(self) -> FritzConnection:
        if self._connection is None:
            self._connection = FritzConnection(**self._args)
        return self._connection

    def get_info(self) -> BoxInfo:
        """Return model, serial number and FRITZ!OS version."""
        with self._lock, _translate_errors():
            info = self._connect().call_action("DeviceInfo1", "GetInfo")
        return BoxInfo(
            info["NewSerialNumber"], info["NewModelName"], info["NewSoftwareVersion"]
        )

    def get_devices(self) -> dict[str, NetworkDevice]:
        """Return all known devices by MAC address."""
        with self._lock:
            devices = self._get_devices()
            try:
                with _translate_errors():
                    mesh = parse_mesh(FritzHosts(self._connect()).get_mesh_topology())
            except (FritzManagerError, ValueError):
                mesh = {}
        return {
            mac: replace(device, connected_to=mesh[mac][0], ssid=mesh[mac][1])
            if mac in mesh
            else device
            for mac, device in devices.items()
        }

    def _get_devices(self) -> dict[str, NetworkDevice]:
        with _translate_errors():
            raw = FritzHosts(self._connect()).get_hosts_attributes()
        return {dev.mac: dev for item in raw if (dev := parse_device(item))}

    def rename(self, mac: str, name: str) -> None:
        """Rename a device inside the FRITZ!Box."""
        with self._lock, _translate_errors():
            FritzHosts(self._connect()).set_host_name(mac, name)

    def set_internet(
        self, mac: str, allowed: bool, protected_ips: set[str]
    ) -> NetworkDevice:
        """Allow or block internet access and return the state afterwards.

        The FRITZ!Box takes an IP address, not a MAC. The list is therefore read
        again first, so that an address given to another device in the meantime
        never blocks the wrong one.
        """
        with self._lock:
            device = self._find_for_write(mac)
            if not allowed and device.ip in protected_ips:
                raise FritzManagerError(PROTECTED)
            with _translate_errors():
                self._connect().call_action(
                    "X_AVM-DE_HostFilter1",
                    "DisallowWANAccessByIP",
                    NewIPv4Address=device.ip,
                    NewDisallow=not allowed,
                )
            if after := self._wait_for(
                device, lambda item: item.internet in (None, allowed)
            ):
                return after
        raise FritzManagerError(
            "The FRITZ!Box accepted the change, but the device is still "
            + ("blocked, probably by its access profile" if allowed else "allowed")
        )

    def set_profile(
        self, mac: str, profile: str, protected_ips: set[str]
    ) -> NetworkDevice:
        """Assign an access profile and return the state afterwards."""
        with self._lock:
            device = self._find_for_write(mac)
            if device.ip in protected_ips:
                raise FritzManagerError(PROTECTED)
            with _translate_errors():
                self._connect().call_action(
                    "X_AVM-DE_HostFilter1",
                    "AddHostEntryToFilterProfile",
                    NewIPv4Address=device.ip,
                    NewFilterProfileID=profile,
                )
            if after := self._wait_for(device, lambda item: item.profile == profile):
                return after
        raise FritzManagerError("The FRITZ!Box did not take over the profile")

    def set_priority(self, mac: str, priority: bool) -> NetworkDevice:
        """Prefer a device when the connection is busy."""
        with self._lock:
            device = self._find_for_write(mac)
            with _translate_errors():
                self._connect().call_action(
                    "Hosts1",
                    "X_AVM-DE_SetPrioritizationByIP",
                    arguments={
                        "NewIPAddress": device.ip,
                        "NewX_AVM-DE_Priority": priority,
                    },
                )
            if after := self._wait_for(
                device, lambda item: item.priority in (None, priority)
            ):
                return after
        raise FritzManagerError("The FRITZ!Box did not take over the priority")

    def _wait_for(
        self, device: NetworkDevice, done: Callable[[NetworkDevice], bool]
    ) -> NetworkDevice | None:
        for delay in CONFIRM_DELAYS:
            time.sleep(delay)
            after = self._get_devices().get(device.mac, device)
            if done(after):
                return after
        return None

    def _find_for_write(self, mac: str) -> NetworkDevice:
        """Read the device again and make sure its address is its own."""
        devices = self._get_devices()
        if (device := devices.get(mac)) is None:
            raise FritzManagerError("Device is no longer known to the FRITZ!Box")
        if not device.ip:
            raise FritzManagerError("Device has no IPv4 address at the moment")
        if any(
            other.mac != mac and other.ip == device.ip and other.active
            for other in devices.values()
        ):
            raise FritzManagerError("Another active device uses this IP address")
        return device

    def wake(self, mac: str) -> None:
        """Send a Wake on LAN packet."""
        with self._lock, _translate_errors():
            self._connect().call_action(
                "Hosts1", "X_AVM-DE_WakeOnLANByMACAddress", NewMACAddress=mac
            )

    def get_extras(self, today: date) -> BoxExtras:
        """Read Wi-Fi channels and missed calls; leave out what is refused."""
        channels = {}
        for index in (1, 2):
            try:
                with self._lock, _translate_errors():
                    info = self._connect().call_action(
                        f"WLANConfiguration{index}", "GetInfo"
                    )
            except FritzManagerError:
                continue
            if info.get("NewEnable") and info.get("NewChannel"):
                channels[index] = info["NewChannel"]
        try:
            missed = sum(
                call["type"] == MISSED_CALL
                and (call["date"] or "").startswith(today.isoformat())
                for call in self.get_calls(1)
            )
        except FritzManagerError:
            missed = None
        return BoxExtras(
            channels,
            missed,
            self._optional(self._get_profiles),
            self._optional(self._get_alarms),
            self._optional(self._get_servers),
        )

    def _optional[T](self, func: Callable[[FritzConnection], dict[T, Any]]):
        """Run a query that not every box or login supports."""
        try:
            with self._lock, _translate_errors():
                return func(self._connect())
        except (FritzManagerError, ElementTree.ParseError, KeyError):
            return {}

    @staticmethod
    def _get_profiles(connection: FritzConnection) -> dict[str, str]:
        answer = connection.call_action("X_AVM-DE_HostFilter1", "GetFilterProfiles")
        return parse_profiles(answer["NewFilterProfileList"])

    @staticmethod
    def _get_alarms(connection: FritzConnection) -> dict[int, AlarmClock]:
        result = {}
        for index in range(ALARM_CLOCKS):
            item = connection.call_action(
                "X_VoIP1", "X_AVM-DE_GetAlarmClock", NewIndex=index
            )
            prefix = "NewX_AVM-DE_AlarmClock"
            clock = str(item[f"{prefix}Time"]).zfill(4)
            result[index] = AlarmClock(
                enabled=item[f"{prefix}Enable"],
                name=item[f"{prefix}Name"],
                time=f"{clock[:2]}:{clock[2:]}",
                weekdays=item[f"{prefix}Weekdays"] or "",
                phone=item[f"{prefix}PhoneName"] or "",
            )
        return result

    @staticmethod
    def _get_servers(connection: FritzConnection) -> dict[str, bool]:
        info = connection.call_action("X_AVM-DE_Storage1", "GetInfo")
        return {key: info[argument] for key, (_, argument) in SERVERS.items()}

    def set_alarm(self, index: int, enabled: bool) -> None:
        """Switch an alarm clock on or off."""
        with self._lock, _translate_errors():
            self._connect().call_action(
                "X_VoIP1",
                "X_AVM-DE_SetAlarmClockEnable",
                arguments={
                    "NewIndex": index,
                    "NewX_AVM-DE_AlarmClockEnable": enabled,
                },
            )

    def set_server(self, key: str, enabled: bool) -> None:
        """Switch a file server in the home network on or off."""
        action, argument = SERVERS[key]
        with self._lock, _translate_errors():
            self._connect().call_action(
                "X_AVM-DE_Storage1", action, arguments={argument: enabled}
            )

    def get_calls(self, days: int) -> list[dict[str, Any]]:
        """Return the call list of the last days, newest first."""
        with self._lock, _translate_errors():
            calls = FritzCall(self._connect()).get_calls(days=days)
            return [
                {
                    "type": call.type,
                    "name": call.Name or None,
                    "caller": call.Caller or None,
                    "called": call.Called or None,
                    "date": call.date.isoformat() if call.date else None,
                    "duration": int(call.duration.total_seconds())
                    if call.duration
                    else 0,
                }
                for call in calls
            ]

    def get_capabilities(self) -> dict[str, dict[str, list[str]]]:
        """Return every service, its actions and their input arguments."""
        with self._lock, _translate_errors():
            services = self._connect().services
            return {
                name: {
                    action_name: [
                        argument.name
                        for argument in action.arguments.values()
                        if argument.direction == "in"
                    ]
                    for action_name, action in service.actions.items()
                }
                for name, service in services.items()
            }

    def read(
        self, service: str, action: str, arguments: dict[str, Any]
    ) -> dict[str, Any]:
        """Call any reading action. Secrets in the answer are masked."""
        if not READ_ACTION.match(action):
            raise FritzManagerError("Only actions that read (Get…) are allowed")
        with self._lock, _translate_errors():
            answer = self._connect().call_action(service, action, arguments=arguments)
        return {
            key: "***"
            if SECRET.search(key)
            else value
            if isinstance(value, (str, int, float, bool)) or value is None
            else str(value)
            for key, value in answer.items()
        }
