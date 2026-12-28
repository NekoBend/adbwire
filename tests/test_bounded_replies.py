"""What a device or a server that answers too much can cost the caller."""

from __future__ import annotations

import tracemalloc
from typing import TYPE_CHECKING

import pytest

from adbwire import adb
from adbwire.adb import MAX_SHORT_OUTPUT_BYTES, AdbClient, ServerAddress
from adbwire.errors import AdbError, DeviceNotFoundError
from adbwire.select import IDENTITY_COMMAND, _parse_identity, device_details

from .pin_device import SERIAL, BarePin, Phone, pinned, read, send

if TYPE_CHECKING:
    from collections.abc import Callable

    from .fake_adb_server import FakeAdbServer

MIB = 1024 * 1024
TOO_MUCH = b"1\n" * (MAX_SHORT_OUTPUT_BYTES // 2) + b"\n"


def peak_of(call: Callable[[], object]) -> int:
    """The most memory that Python held for `call`, in bytes."""
    tracemalloc.start()
    try:
        call()
        return tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()


def test_a_long_identity_reply_is_not_split_into_all_its_lines() -> None:
    text = "\n" * (2 * MIB)
    assert _parse_identity(text) is None
    assert peak_of(lambda: _parse_identity(text)) < 8 * MIB


@pytest.mark.parametrize("end", ["", "\n", "\r\n"])
def test_an_identity_has_exactly_four_lines(end: str) -> None:
    text = "1\nserial\nprint\n3ea6a12b-8379-445f-852a-73a2c4c3ff17"
    identity = _parse_identity(text + end)
    assert identity is not None
    assert identity.boot_id == "3ea6a12b-8379-445f-852a-73a2c4c3ff17"
    assert _parse_identity(text + "\n\n") is None
    assert _parse_identity(text + "\nmore") is None


class _Drops:
    """A socket that delivers one byte at a time."""

    def __init__(self, size: int) -> None:
        self.left = size

    def gettimeout(self) -> None:
        return None

    def settimeout(self, _timeout: float | None) -> None:
        return None

    def recv(self, _size: int) -> bytes:
        if not self.left:
            return b""
        self.left -= 1
        # A new object each time, as a real socket gives.
        return bytes(bytearray((self.left % 251,)))


def test_output_in_tiny_pieces_costs_about_its_size() -> None:
    size = 200_000
    got: list[bytes] = []
    peak = peak_of(
        lambda: got.append(adb._read_to_eof(_Drops(size), "shell:x"))  # ty: ignore[invalid-argument-type]
    )
    assert len(got[0]) == size
    assert peak < 5 * size


def test_a_property_that_is_too_long_counts_as_unreadable(
    fake_adb: FakeAdbServer,
) -> None:
    fake_adb.add_device(SERIAL)
    padded = b" " * MAX_SHORT_OUTPUT_BYTES + b"35\n"  # a level, but for its size
    fake_adb.on_shell(SERIAL, "getprop ro.build.version.sdk", padded)
    fake_adb.on_shell(SERIAL, "getprop ro.kernel.qemu", b"1\n")
    (found,) = device_details(adb_server=fake_adb.address, start_server=False)
    assert (found.api_level, found.emulator) == (None, True)


def test_an_identity_that_is_too_long_pins_nothing(fake_adb: FakeAdbServer) -> None:
    phone = Phone(fake_adb)
    phone.identity_replies = [TOO_MUCH]
    with pytest.raises(AdbError, match=f"larger than {MAX_SHORT_OUTPUT_BYTES} bytes"):
        BarePin(adb_server=fake_adb.address, pin=True)


def test_an_identity_that_is_too_long_proves_nothing(fake_adb: FakeAdbServer) -> None:
    phone = Phone(fake_adb)
    device, _ = pinned(phone)
    device._epoch += 1  # a request failed: the next read proves the device again
    phone.identity_replies = [TOO_MUCH]
    assert read(device) == "ok\n"  # proven by the second identity read
    assert phone.asked.count(f"shell:{IDENTITY_COMMAND}") == 2
    assert send(device) == "ok\n"


def test_other_commands_keep_the_large_limit(fake_adb: FakeAdbServer) -> None:
    fake_adb.add_device(SERIAL)
    fake_adb.on_shell(SERIAL, "cat file", TOO_MUCH)
    host, port = fake_adb.address.removeprefix("tcp:").rsplit(":", 1)
    client = AdbClient(ServerAddress(host, int(port)))
    assert client.shell(SERIAL, "cat file") == TOO_MUCH
    with pytest.raises(AdbError, match="larger than 100 bytes") as caught:
        client.shell(SERIAL, "cat file", _max_output=100)
    assert not isinstance(caught.value, DeviceNotFoundError)
