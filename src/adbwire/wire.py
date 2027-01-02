"""The rules of the adb server's protocol, without a connection.

For code that talks to the adb server in its own way, for example with
asyncio. Nothing here opens a socket or waits; `adbwire.adb` follows the same
rules.

A request is its length as four hexadecimal digits and then its text in UTF-8.
The server answers ``OKAY``, or ``FAIL`` and a text. That text comes as a
length of four hexadecimal digits and then that many bytes, and so do the
device list and the features of a device after their ``OKAY``. After the
``OKAY`` to `transport_request` nothing follows: the server waits for the next
request.
"""

from __future__ import annotations

import re
from typing import Final

from adbwire.errors import (
    AdbError,
    AdbwireError,
    DeviceNotFoundError,
    DeviceOfflineError,
    DeviceUnauthorizedError,
)
from adbwire.failure import _shown

__all__ = [
    "DEVICES_REQUEST",
    "MAX_REQUEST",
    "encode_request",
    "features_request",
    "parse_features",
    "parse_length",
    "parse_status",
    "refusal",
    "transport_request",
]

# The request for the device list; `adbwire.adb.parse_devices` reads its answer.
DEVICES_REQUEST: Final = "host:devices-l"

# The longest request, in bytes as UTF-8: its length has four digits.
MAX_REQUEST: Final = 0xFFFF
_HEX4 = re.compile(rb"[0-9a-fA-F]{4}")
# How the texts begin that adb answers when it cannot give the device. Older
# versions do not name the serial.
_NOT_FOUND = re.compile(
    r"device +(?:'.*' +)?not found|no device", re.DOTALL | re.IGNORECASE
)
_UNAUTHORIZED = re.compile(r"device +unauthorized", re.IGNORECASE)
_OFFLINE = re.compile(r"device +offline", re.IGNORECASE)


def _plain_text(value: object, name: str) -> str:
    """`value` as a plain str, or `TypeError` when it is no string.

    Sent through an f-string as it is, ``b"x"`` would become ``b'x'``, and a
    str subclass could write itself another way.
    """
    # type() and not isinstance(): an object may claim another class.
    if not issubclass(type(value), str):
        msg = f"{name} must be a string, not {type(value).__name__}"
        raise TypeError(msg)
    return str.__str__(value)


def _parse_hex4(raw: bytes) -> int | None:
    return int(raw, 16) if _HEX4.fullmatch(raw) else None


def _is_okay(status: bytes) -> bool | None:
    """True for OKAY, False for FAIL, None for anything else."""
    if status == b"OKAY":
        return True
    return False if status == b"FAIL" else None


def encode_request(request: str) -> bytes:
    """Return the bytes that send `request`: its length, then its text.

    Raises:
        TypeError: `request` is not a string.
        ValueError: It is longer than `MAX_REQUEST` bytes, or not all of it can be
            written as UTF-8.
    """
    payload = _plain_text(request, "request").encode("utf-8")
    if len(payload) > MAX_REQUEST:
        msg = (
            f"request is too long for the adb protocol: {len(payload)} bytes,"
            f" at most {MAX_REQUEST}"
        )
        raise ValueError(msg)
    return b"%04x" % len(payload) + payload


def parse_length(raw: bytes) -> int:
    """Read a length: exactly four hexadecimal digits.

    Raises:
        AdbError: `raw` is anything else. ``details`` has ``reason``
            ``"invalid_length"`` and the bytes, in hexadecimal, as ``raw``.
    """
    length = _parse_hex4(raw)
    if length is None:
        msg = "adb server sent an invalid length"
        raise AdbError(msg, details={"reason": "invalid_length", "raw": raw.hex()})
    return length


def parse_status(raw: bytes) -> bool:
    """Read the status of an answer: True for ``OKAY``, False for ``FAIL``.

    Raises:
        AdbError: `raw` is anything else. ``details`` has ``reason``
            ``"invalid_status"`` and the bytes, in hexadecimal, as ``raw``.
    """
    okay = _is_okay(raw)
    if okay is None:
        msg = "adb server sent an unknown status"
        raise AdbError(msg, details={"reason": "invalid_status", "raw": raw.hex()})
    return okay


def refusal(request: str, message: str, serial: str | None = None) -> AdbwireError:
    """Return the error for a `request` that the server answered with ``FAIL``.

    `message` is the text of the FAIL. The error has it, unchanged, as
    ``details["message"]``. Pass `serial` when the request selects or names a
    device: a text that says so then gives `DeviceNotFoundError`,
    `DeviceUnauthorizedError` or `DeviceOfflineError`. Every other text, and
    each one without `serial`, gives `AdbError`.

    The kind is read from how `message` begins, for adb has no code for it.
    Leave `serial` out for a service on a device that is selected already: its
    text is not about the choice of the device.

    Raises:
        TypeError: An argument is not a string (`serial` may be None).
    """
    request = _plain_text(request, "request")
    message = _plain_text(message, "message")
    if serial is not None:
        serial = _plain_text(serial, "serial")
        details = {"serial": serial, "message": message}
        if _NOT_FOUND.match(message):
            return DeviceNotFoundError(f"device {serial!r} not found", details=details)
        if _UNAUTHORIZED.match(message):
            return DeviceUnauthorizedError(
                f"device {serial!r} is unauthorized", details=details
            )
        if _OFFLINE.match(message):
            return DeviceOfflineError(f"device {serial!r} is offline", details=details)
    return AdbError(
        f"adb server refused the request: {_shown(message)}",
        details={"request": request, "message": message},
    )


def transport_request(serial: str) -> str:
    """Return the request that selects a device for the next request on the
    same connection.

    Raises:
        TypeError: `serial` is not a string. Nothing else is checked.
    """
    return f"host:transport:{_plain_text(serial, 'serial')}"


def features_request(serial: str) -> str:
    """Return the request for the features of a device; `parse_features` reads
    its answer.

    Raises:
        TypeError: `serial` is not a string. Nothing else is checked.
    """
    return f"host-serial:{_plain_text(serial, 'serial')}:features"


def parse_features(raw: bytes) -> frozenset[str]:
    """Read the answer to `features_request`, such as ``b"cmd,shell_v2"``.

    Pass only the list: the bytes after ``OKAY`` and the length. Empty names
    are left out, and bytes that are not UTF-8 become U+FFFD.
    """
    names = raw.decode("utf-8", "replace").strip().split(",")
    return frozenset(name for name in names if name)
