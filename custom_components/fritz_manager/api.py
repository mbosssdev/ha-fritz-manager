"""Small synchronous client for the FRITZ!Box TR-064 interface.

Only listing hosts, renaming a host and allowing/blocking its internet access
are implemented. Every method blocks and must run in an executor thread.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from threading import Lock
import time
from typing import Any

from fritzconnection import FritzConnection
from fritzconnection.core.exceptions import (
    FritzAuthorizationError,
    FritzConnectionException,
    FritzSecurityError,
)
from fritzconnection.lib.fritzhosts import FritzHosts
from requests.exceptions import RequestException

TIMEOUT = 15
MAX_NAME_LENGTH = 63
# The box may need a moment until its host list shows a change.
CONFIRM_DELAYS = (0, 1, 2)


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
    )


@contextmanager
def _translate_errors() -> Iterator[None]:
    """Turn library errors into ours, without passing on URLs or logins."""
    try:
        yield
    except (FritzAuthorizationError, FritzSecurityError) as err:
        raise FritzManagerAuthError("Login or permission refused") from err
    except FritzConnectionException as err:
        # 866: second factor required, 867/868: blocked or busy confirming.
        if any(code in str(err) for code in ("866", "867", "868")):
            raise FritzManagerConfirmationError("Confirmation required") from err
        raise FritzManagerError(f"Request refused ({type(err).__name__})") from err
    except (RequestException, OSError) as err:
        raise FritzManagerError(f"Not reachable ({type(err).__name__})") from err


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
            return self._get_devices()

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
            if not allowed and device.ip in protected_ips:
                raise FritzManagerError(
                    "This is Home Assistant itself; blocking it would cut you off"
                )
            with _translate_errors():
                self._connect().call_action(
                    "X_AVM-DE_HostFilter1",
                    "DisallowWANAccessByIP",
                    NewIPv4Address=device.ip,
                    NewDisallow=not allowed,
                )
            for delay in CONFIRM_DELAYS:
                time.sleep(delay)
                after = self._get_devices().get(mac, device)
                if after.internet in (None, allowed):
                    return after
        raise FritzManagerError(
            "The FRITZ!Box accepted the change, but the device is still "
            + ("blocked, probably by its access profile" if allowed else "allowed")
        )
