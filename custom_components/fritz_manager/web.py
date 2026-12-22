"""Reads selected pages of the FRITZ!Box web interface.

This interface is not documented and may change with every FRITZ!OS. Only the
pages listed in PAGES can be requested, and every session is closed again.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any
from xml.etree import ElementTree

import requests
from urllib3 import disable_warnings
from urllib3.exceptions import InsecureRequestWarning

from .api import (
    SECRET,
    TIMEOUT,
    FritzManagerAuthError,
    FritzManagerError,
    normalize_mac,
)

NO_SESSION = "0000000000000000"
DEVICE_LIST = "netDev"
DEVICE_FORM = "edit_device"
PAGES = (DEVICE_LIST, DEVICE_FORM)


def solve_challenge(challenge: str, password: str) -> str:
    """Answer the login challenge without sending the password itself."""
    if challenge.startswith("2$"):
        _, rounds_1, salt_1, rounds_2, salt_2 = challenge.split("$")
        first = hashlib.pbkdf2_hmac(
            "sha256", password.encode(), bytes.fromhex(salt_1), int(rounds_1)
        )
        second = hashlib.pbkdf2_hmac(
            "sha256", first, bytes.fromhex(salt_2), int(rounds_2)
        )
        return f"{salt_2}${second.hex()}"
    # Old FRITZ!OS versions; the protocol requires MD5 here.
    digest = hashlib.md5(
        f"{challenge}-{password}".encode("utf-16-le"), usedforsecurity=False
    )
    return f"{challenge}-{digest.hexdigest()}"


def mask(value: Any, key: str = "") -> Any:
    """Hide secrets, but keep the structure of the data."""
    if isinstance(value, dict):
        return {name: mask(item, str(name)) for name, item in value.items()}
    if isinstance(value, list):
        return [mask(item, key) for item in value]
    return "***" if value and isinstance(value, str) and SECRET.search(key) else value


class FritzWeb:
    """Short sessions with the web interface."""

    def __init__(self, host: str, username: str, password: str, use_tls: bool) -> None:
        """Store the login; nothing is sent yet."""
        self._username = username
        self._password = password
        self._base = f"{'https' if use_tls else 'http'}://{host}"

    @contextmanager
    def _session(self) -> Iterator[tuple[requests.Session, str]]:
        """Log in, and always log out again."""
        with requests.Session() as http:
            # The FRITZ!Box signs its certificate itself.
            http.verify = False
            disable_warnings(InsecureRequestWarning)
            try:
                sid = self._login(http)
                try:
                    yield http, sid
                finally:
                    http.post(
                        f"{self._base}/login_sid.lua?version=2",
                        data={"logout": "1", "sid": sid},
                        timeout=TIMEOUT,
                    )
            except (requests.RequestException, ElementTree.ParseError) as err:
                # Without the original error: it would contain the session ID.
                raise FritzManagerError(
                    f"Web interface not usable ({type(err).__name__})"
                ) from None

    def _login(self, http: requests.Session) -> str:
        url = f"{self._base}/login_sid.lua?version=2"
        state = self._parse(http.get(url, timeout=TIMEOUT))
        if wait := int(state.findtext("BlockTime") or 0):
            # Trying anyway would only make the FRITZ!Box wait longer.
            raise FritzManagerError(f"Login is locked for another {wait} seconds")
        answer = solve_challenge(state.findtext("Challenge") or "", self._password)
        state = self._parse(
            http.post(
                url,
                data={"username": self._username, "response": answer},
                timeout=TIMEOUT,
            )
        )
        sid = state.findtext("SID") or NO_SESSION
        if sid == NO_SESSION:
            raise FritzManagerAuthError("The web interface refused the login")
        return sid

    @staticmethod
    def _parse(response: requests.Response) -> ElementTree.Element:
        response.raise_for_status()
        return ElementTree.fromstring(response.content)

    def _page(
        self, http: requests.Session, sid: str, page: str, **fields: str
    ) -> dict[str, Any]:
        if page not in PAGES:
            raise FritzManagerError("This page is not allowed")
        response = http.post(
            f"{self._base}/data.lua",
            data={"xhr": "1", "sid": sid, "lang": "de", "page": page, **fields},
            timeout=TIMEOUT,
        )
        response.raise_for_status()
        try:
            answer = response.json()
        except ValueError:
            raise FritzManagerError("Unexpected answer of the web interface") from None
        if not isinstance(answer, dict) or not isinstance(answer.get("data"), dict):
            raise FritzManagerError("Unexpected answer of the web interface")
        return answer["data"]

    def read_device_list(self) -> dict[str, Any]:
        """Return the list of network devices as the web interface sees it."""
        with self._session() as (http, sid):
            return mask(self._page(http, sid, DEVICE_LIST, xhrId="all"))

    def read_device_form(self, mac: str) -> dict[str, Any]:
        """Return the form for one device."""
        with self._session() as (http, sid):
            listing = self._page(http, sid, DEVICE_LIST, xhrId="all")
            uid = find_uid(listing, mac)
            form = self._page(http, sid, DEVICE_FORM, dev=uid)
        return {"uid": uid, "form": mask(form)}


def find_uid(listing: dict[str, Any], mac: str) -> str:
    """Find the internal ID of a device by its MAC address."""
    for group in ("active", "passive"):
        for item in listing.get(group) or []:
            try:
                if normalize_mac(str(item.get("mac") or "")) == mac:
                    return str(item["UID"])
            except (ValueError, KeyError):
                continue
    raise FritzManagerError("The web interface does not list this device")
