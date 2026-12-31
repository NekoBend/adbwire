"""Device lists with unusual white space, an answer whose length cannot be read,
a connection that is interrupted, and unusual paths to adb."""

from __future__ import annotations

import os
import sys
from typing import TYPE_CHECKING

import pytest

from adbwire import adb
from adbwire.adb import (
    DEFAULT_SERVER,
    AdbClient,
    ServerAddress,
    find_adb,
    parse_devices,
    parse_devices_l,
)
from adbwire.errors import AdbError, DeviceOfflineError
from adbwire.select import select_device

if TYPE_CHECKING:
    import socket
    from pathlib import Path

    from .fake_adb_server import FakeAdbServer

# White space and line ends of Unicode, all but the plain space and the line feed.
ODD = "\t\r\x0b\x0c\x1c\x1d\x1e\x1f\x85\xa0\u1680\u2003\u2028\u2029\u202f\u3000"


def listed(monkeypatch: pytest.MonkeyPatch, text: str) -> list[tuple[str, str, bool]]:
    """(serial, state, serial_exact) of the devices that a server lists."""
    client = AdbClient(DEFAULT_SERVER, start_server=False)
    monkeypatch.setattr(client, "_host_query", lambda _request: text.encode())
    devices = client.devices()
    assert devices == parse_devices_l(text) == parse_devices(text.encode())
    return [(d.serial, d.state, d.serial_exact) for d in devices]


@pytest.mark.parametrize("odd", ODD, ids=ascii)
@pytest.mark.parametrize("serial", ["LAB{}", "{}LAB", "LAB{}1"])
def test_unusual_white_space_belongs_to_the_serial(
    monkeypatch: pytest.MonkeyPatch, serial: str, odd: str
) -> None:
    whole = serial.format(odd)
    text = f"{whole:<22} device transport_id:1\n{'LAB':<22} device transport_id:2\n"
    assert listed(monkeypatch, text) == [
        (whole, "device", True),
        ("LAB", "device", True),
    ]


# The last one fits into an answer, but not into a request with it.
@pytest.mark.parametrize("serial", ["a\0b", "a\rb", "x" * 65_521])
def test_a_serial_is_listed_without_a_check_of_its_length_or_characters(
    serial: str,
) -> None:
    (found,) = parse_devices(f"{serial} device\n".encode())
    assert (found.serial, found.state, found.serial_exact) == (serial, "device", True)


@pytest.mark.parametrize(
    ("raw", "found"),
    [
        (b"", []),
        (b"\n\n", []),
        (b"only-a-serial\n", []),
        (b"(no serial number)  device\n", [("(no serial number)", "device", True)]),
    ],
)
def test_what_an_answer_without_ordinary_entries_gives(
    raw: bytes, found: list[tuple[str, str, bool]]
) -> None:
    listed = [(d.serial, d.state, d.serial_exact) for d in parse_devices(raw)]
    assert listed == found


def test_every_parser_is_exported() -> None:
    assert {"parse_devices", "parse_devices_l"} <= set(adb.__all__)


@pytest.mark.parametrize(
    "serial",
    ["emulator-5554", "0123456789ABCDEF", "192.168.1.5:5555", "x" * 40, "[::1]:5555"],
)
@pytest.mark.parametrize("end", ["\n", "\r\n", ""], ids=ascii)
def test_an_ordinary_serial_and_its_line_are_read_as_before(
    monkeypatch: pytest.MonkeyPatch, serial: str, end: str
) -> None:
    text = f"\n{serial:<22} no permissions (user); see [x] usb:1-1 model:P_7{end}"
    assert listed(monkeypatch, text) == [
        (serial, "no permissions (user); see [x]", True)
    ]
    assert parse_devices_l(text)[0].model == "P_7"


def client_for(fake_adb: FakeAdbServer) -> AdbClient:
    host, port = fake_adb.address.removeprefix("tcp:").rsplit(":", 1)
    return AdbClient(ServerAddress(host, int(port)))


@pytest.mark.parametrize("status", [b"OKAY", b"FAIL"])
def test_a_length_that_cannot_be_read_is_in_the_details(
    fake_adb: FakeAdbServer, status: bytes
) -> None:
    fake_adb.send_raw("host:devices-l", status + b"\x1b[3zREST")
    with pytest.raises(AdbError) as caught:
        client_for(fake_adb).devices()
    assert str(caught.value) == "adb server sent an invalid length"
    assert caught.value.details == {"request": "host:devices-l", "length": "1b5b337a"}


def test_an_interrupt_right_after_the_connect_closes_the_socket(
    fake_adb: FakeAdbServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    sockets: list[socket.socket] = []

    def interrupted(sock: socket.socket, *_args: object) -> None:
        sockets.append(sock)
        raise KeyboardInterrupt

    monkeypatch.setattr(adb._Socket, "setsockopt", interrupted, raising=False)
    with pytest.raises(KeyboardInterrupt):
        client_for(fake_adb)._open()
    assert [sock.fileno() for sock in sockets] == [-1]


@pytest.mark.parametrize("end", ["/", "//", "/.", "/./"])
def test_a_path_that_names_a_directory_is_not_taken_as_adb(
    tmp_path: Path, end: str
) -> None:
    path = tmp_path / "adb.exe"
    path.write_bytes(b"")
    path.chmod(0o755)
    assert adb._named_adb(str(path), "adb", "") == path
    with pytest.raises(ValueError, match=r"^adb: not an existing file: ") as caught:
        adb._named_adb(f"{path}{end}", "adb", "")
    assert str(caught.value).endswith(f"adb.exe{end}")


@pytest.mark.parametrize("end", ["", "/", "/."])
def test_the_error_of_a_path_that_was_refused_before_is_the_same(
    tmp_path: Path, end: str
) -> None:
    with pytest.raises(ValueError, match="not an existing file") as caught:
        adb._named_adb(f"{tmp_path}{end}", "adb", "")
    assert str(caught.value) == f"adb: not an existing file: {tmp_path}"


@pytest.mark.parametrize(
    ("platform", "found"), [("win32", "old"), ("linux", "new"), ("darwin", "new")]
)
def test_quotes_around_an_entry_of_path_are_removed_on_windows_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, platform: str, found: str
) -> None:
    monkeypatch.setattr(sys, "platform", platform)
    name = "adb.exe" if platform == "win32" else "adb"
    for folder in ("old", "new"):
        (tmp_path / folder).mkdir()
        (tmp_path / folder / name).write_bytes(b"")
        (tmp_path / folder / name).chmod(0o755)
    quoted = f'"{tmp_path / "old"}"'
    path = os.pathsep.join([quoted, str(tmp_path / "new")])
    assert find_adb(None, {"PATH": path}) == tmp_path / found / name
    alone = tmp_path / "old" / name if platform == "win32" else None
    assert find_adb(None, {"PATH": quoted}) == alone


@pytest.mark.parametrize(
    "line",
    [
        " LAB device",
        "  LAB                 device transport_id:1",
        "(no serial number)x device",
        "(no serial number)\u00a0device",
        "(no serial number)",
        "LAB \t transport_id:1",  # a state is missing
        "LAB \tmodel:X transport_id:1",
        "LAB \u00a0",
        "LAB \u00a0 \t usb:1-1",
    ],
)
def test_a_line_without_a_sure_serial_or_a_state_is_skipped(line: str) -> None:
    raw = f"{line}\nR5 device\n".encode()
    assert [d.serial for d in parse_devices(raw)] == ["R5"]
    assert parse_devices_l(raw.decode()) == parse_devices(raw)


@pytest.mark.parametrize("odd", ODD, ids=ascii)
@pytest.mark.parametrize("state", ["{}device", "device{}", "{} device", "device {}"])
def test_a_state_with_unusual_white_space_is_not_ready(state: str, odd: str) -> None:
    line = f"LAB {state.format(odd)} transport_id:1"
    (found,) = parse_devices(f"{line}\n".encode())
    assert (found.serial, found.state) == ("LAB", state.format(odd))
    assert found.transport_id == 1
    with pytest.raises(DeviceOfflineError):
        select_device([found], "LAB", {})


def test_a_value_keeps_unusual_white_space() -> None:
    (found,) = parse_devices("LAB device model:a\u00a0b transport_id:1\r\n".encode())
    assert (found.state, found.model) == ("device", "a\u00a0b")
    assert found.transport_id == 1
