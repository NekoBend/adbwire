"""Serials that the adb server sends and that are not UTF-8, and the option
that every connection gets."""

from __future__ import annotations

import socket
from typing import TYPE_CHECKING

import pytest

from adbwire import adb
from adbwire.adb import (
    DEFAULT_SERVER,
    AdbClient,
    DeviceInfo,
    ServerAddress,
    parse_devices,
    parse_devices_l,
)

if TYPE_CHECKING:
    from .fake_adb_server import FakeAdbServer


def listed(monkeypatch: pytest.MonkeyPatch, raw: bytes) -> list[DeviceInfo]:
    client = AdbClient(DEFAULT_SERVER, start_server=False)
    monkeypatch.setattr(client, "_host_query", lambda _request: raw)
    found = client.devices()
    assert parse_devices(raw) == found  # the same without a client
    return found


def test_a_serial_that_is_not_utf8_is_marked(monkeypatch: pytest.MonkeyPatch) -> None:
    raw = (
        b"emulator-5554          device model:Pixel transport_id:1\n"
        b"bad\xff\xfe               device transport_id:2\n"
        b"cut\xe3\x81               offline transport_id:3\n"
    )
    found = listed(monkeypatch, raw)
    assert [(d.serial, d.serial_exact, d.transport_id) for d in found] == [
        ("emulator-5554", True, 1),
        ("bad\ufffd\ufffd", False, 2),
        ("cut\ufffd", False, 3),
    ]


def test_a_serial_with_the_replacement_character_itself_is_exact(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    raw = "bad\ufffd device transport_id:1\n".encode() + b"bad\xff device\n"
    assert [(d.serial, d.serial_exact) for d in listed(monkeypatch, raw)] == [
        ("bad\ufffd", True),
        ("bad\ufffd", False),
    ]


@pytest.mark.parametrize(
    "rest",
    [b"device model:\xff", b"no permissions (\xff); see", b"device \xff:x"],
    ids=["model", "state", "key"],
)
def test_other_text_that_is_not_utf8_marks_nothing(
    monkeypatch: pytest.MonkeyPatch, rest: bytes
) -> None:
    (found,) = listed(monkeypatch, b"serial " + rest + b"\n")
    assert (found.serial, found.serial_exact) == ("serial", True)


@pytest.mark.parametrize(
    "raw",
    [
        b"",
        b"\n\n",
        b"\xff\n",
        b"\xffonly-a-serial\nemulator-5554 device\n",
        "a device\u2028b\u0085c offline\r\nd device".encode(),
        b"(no serial number)   no permissions (user in plugdev); transport_id:4\n",
        b"a\xff\x0bb device\rc\xf0\x9f device\x1cd device\n",
    ],
)
def test_the_rest_is_read_as_the_text_is(
    monkeypatch: pytest.MonkeyPatch, raw: bytes
) -> None:
    def plain(devices: list[DeviceInfo]) -> list[tuple[object, ...]]:
        return [
            (d.serial, d.state, d.model, d.product, d.device, d.transport_id)
            for d in devices
        ]

    text = raw.decode("utf-8", "replace")
    assert plain(listed(monkeypatch, raw)) == plain(parse_devices_l(text))


def test_a_device_made_by_hand_is_exact() -> None:
    assert DeviceInfo("a", "device") == DeviceInfo("a", "device", serial_exact=True)
    assert DeviceInfo("a", "device") != DeviceInfo("a", "device", serial_exact=False)


def test_a_connection_sends_small_requests_at_once(fake_adb: FakeAdbServer) -> None:
    host, port = fake_adb.address.removeprefix("tcp:").rsplit(":", 1)
    with AdbClient(ServerAddress(host, int(port)))._open() as sock:
        assert sock.getsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY) != 0


def test_a_connection_that_refuses_the_option_is_used(
    fake_adb: FakeAdbServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked: list[tuple[object, ...]] = []

    def refuse(_sock: object, *args: object) -> None:
        asked.append(args)
        raise OSError(22, "invalid argument")

    monkeypatch.setattr(adb._Socket, "setsockopt", refuse, raising=False)
    host, port = fake_adb.address.removeprefix("tcp:").rsplit(":", 1)
    assert AdbClient(ServerAddress(host, int(port))).server_version() == 41
    assert asked == [(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)]
