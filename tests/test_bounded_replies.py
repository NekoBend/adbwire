"""What a device or a server that answers too much can cost the caller."""

from __future__ import annotations

import tracemalloc
from typing import TYPE_CHECKING

import pytest

from adbwire import adb
from adbwire.adb import MAX_SHORT_OUTPUT_BYTES, AdbClient, ServerAddress
from adbwire.errors import AdbError, DeviceNotFoundError, InputFailedError
from adbwire.failure import _escaped_line, _input_failure
from adbwire.select import (
    IDENTITY_COMMAND,
    DeviceIdentity,
    _parse_identity,
    device_details,
    parse_identity,
)

from .pin_device import SERIAL, BarePin, Phone, pinned, read, send

if TYPE_CHECKING:
    from collections.abc import Callable

    from .fake_adb_server import FakeAdbServer

MIB = 1024 * 1024
TOO_MUCH = b"1\n" * (MAX_SHORT_OUTPUT_BYTES // 2) + b"\n"


def peak_of(call: Callable[[], object]) -> int:
    """The most memory that Python held for `call`, in bytes."""
    if tracemalloc.is_tracing():
        pytest.skip("memory is traced already (-X tracemalloc)")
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


@pytest.mark.parametrize("end", ["", "uiprobe-exit:0\n", "uiprobe-exit:1\n"])
def test_an_input_reply_is_not_split_into_all_its_lines(end: str) -> None:
    text = "\n" * (2 * MIB) + "\r\n" * 1000 + end
    failure: list[InputFailedError | None] = []
    assert peak_of(lambda: failure.append(_input_failure("tap", {}, text))) < 8 * MIB
    assert (failure[0] is None) == (end == "uiprobe-exit:0\n")
    assert peak_of(lambda: _escaped_line(text)) < 8 * MIB


def test_an_answer_in_tiny_pieces_costs_about_its_size() -> None:
    size = 65_535
    got: list[bytes] = []
    peak = peak_of(
        lambda: got.append(adb._read_exact(_Drops(size), size))  # ty: ignore[invalid-argument-type]
    )
    assert len(got[0]) == size
    assert peak < 5 * size


class _Asked(_Drops):
    """Delivers as much as it is asked for, and notes how much that is."""

    def __init__(self) -> None:
        super().__init__(0)
        self.asked: list[int] = []

    def recv(self, _size: int) -> bytes:
        self.asked.append(_size)
        return b"x" * _size


def test_no_more_than_one_byte_over_the_limit_is_read() -> None:
    sock = _Asked()
    with pytest.raises(AdbError, match="larger than 65546 bytes"):
        adb._read_to_eof(sock, "shell:x", 65_546)  # ty: ignore[invalid-argument-type]
    assert sock.asked == [65_536, 11]


@pytest.mark.parametrize(("size", "fits"), [(100, True), (101, False)])
def test_output_of_exactly_the_limit_is_taken(size: int, fits: bool) -> None:  # noqa: FBT001
    sock = _Drops(size)
    if fits:
        assert len(adb._read_to_eof(sock, "shell:x", 100)) == size  # ty: ignore[invalid-argument-type]
        return
    with pytest.raises(AdbError) as caught:
        adb._read_to_eof(sock, "shell:x", 100)  # ty: ignore[invalid-argument-type]
    assert caught.value.details == {"request": "shell:x"}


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
    device, waits = pinned(phone)
    device._epoch += 1  # a request failed: the next read proves the device again
    # The right identity, but for its size.
    padding = b" " * MAX_SHORT_OUTPUT_BYTES
    phone.identity_replies = [padding + phone.identity_bytes()]
    assert read(device) == "ok\n"  # proven by the second identity read
    assert phone.asked.count(f"shell:{IDENTITY_COMMAND}") == 2
    assert len(waits.pauses) == 1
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


BOOT = "12345678-1234-1234-1234-123456789abc"


@pytest.mark.parametrize(
    ("raw", "found"),
    [
        (f"1\nEMU\nfp/x\n{BOOT}\n", DeviceIdentity(True, "EMU", "fp/x", BOOT)),  # noqa: FBT003
        (f"\r\nR5\r\nfp\r\n{BOOT}\r\n", DeviceIdentity(False, "R5", "fp", BOOT)),  # noqa: FBT003
        ("\nR5\nfp\n\n", DeviceIdentity(False, "R5", "fp", "")),  # noqa: FBT003
        ("\nR5\nfp\nnot a boot id\n", DeviceIdentity(False, "R5", "fp", "")),  # noqa: FBT003
        ("1\nEMU\nfp\n1234", DeviceIdentity(True, "EMU", "fp", "")),  # noqa: FBT003
        ("\n\n\n\n", DeviceIdentity(False, "", "", "")),  # noqa: FBT003
        ("", None),
        ("1\nEMU\nfp\n", None),
    ],
)
def test_the_public_parser_reads_the_bytes_of_the_command(
    raw: str, found: DeviceIdentity | None
) -> None:
    result = parse_identity(raw=raw.encode())
    assert result == found == _parse_identity(raw)
    assert result is None or type(result) is DeviceIdentity


def test_bytes_that_are_not_utf8_are_no_error_in_an_identity() -> None:
    found = parse_identity(b"\nR\xff\nfp\n\n")
    assert found == DeviceIdentity(False, "R\ufffd", "fp", "")  # noqa: FBT003
