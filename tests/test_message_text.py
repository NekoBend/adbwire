"""Text of the adb server or a device in the message of an error.

A message is often printed to a terminal, where a control character in it can
do things. It shows such text escaped; `details` keeps the text as it came.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from adbwire import pin
from adbwire.adb import AdbClient, DeviceInfo, ServerAddress, find_adb
from adbwire.errors import (
    AdbError,
    AdbVariableError,
    AdbwireError,
    DeviceNotFoundError,
)
from adbwire.select import select_device

from .pin_device import SERIAL, BarePin

if TYPE_CHECKING:
    from collections.abc import Callable

    from .fake_adb_server import FakeAdbServer

# Clears the screen, colours the text, sets the title, moves left; C1 CSI;
# turns the direction of the text round.
HOSTILE = "bad\x1b[2J\x1b[31m\x1b]0;x\x07\r\n\x9b1m\u202eend"
SHOWN = r"bad\x1b[2J\x1b[31m\x1b]0;x\x07\r\n\x9b1m\u202eend"


LIMIT = 1000  # characters of the text, before they are escaped


def client_for(server: FakeAdbServer) -> AdbClient:
    host, port = server.address.removeprefix("tcp:").rsplit(":", 1)
    return AdbClient(ServerAddress(host, int(port)))


def test_a_refusal_of_the_server_is_escaped(fake_adb: FakeAdbServer) -> None:
    fake_adb.fail_request("host:version", HOSTILE)
    with pytest.raises(AdbError) as caught:
        client_for(fake_adb).server_version()
    assert str(caught.value) == f"adb server refused the request: {SHOWN}"
    assert caught.value.details["message"] == HOSTILE


def test_a_refused_file_is_escaped(fake_adb: FakeAdbServer) -> None:
    fake_adb.add_device(SERIAL)
    fake_adb.allow_sync(SERIAL)
    fake_adb.fail_pushes(HOSTILE)
    with pytest.raises(AdbError) as caught:
        client_for(fake_adb).push(SERIAL, "/data/local/tmp/x", b"x")
    assert str(caught.value) == f"the device refused the file: {SHOWN}"
    assert caught.value.details["message"] == HOSTILE


@pytest.mark.parametrize(
    "text",
    [
        "couldn't create file: Read-only file system",
        'couldn\'t create file "a"',
        r"remote open '/sdcard/a\b' failed",
        "no such file: /sdcard/\u65e5\u672c\u8a9e",
    ],
)
def test_an_ordinary_text_is_shown_as_it_is(fake_adb: FakeAdbServer, text: str) -> None:
    fake_adb.add_device(SERIAL)
    fake_adb.allow_sync(SERIAL)
    fake_adb.fail_request("host:version", text)
    fake_adb.fail_pushes(text)
    with pytest.raises(AdbError) as caught:
        client_for(fake_adb).server_version()
    assert str(caught.value) == f"adb server refused the request: {text}"
    with pytest.raises(AdbError) as caught:
        client_for(fake_adb).push(SERIAL, "/data/local/tmp/x", b"x")
    assert str(caught.value) == f"the device refused the file: {text}"


def test_a_long_text_is_cut_in_the_message_only(fake_adb: FakeAdbServer) -> None:
    text = "x" * (LIMIT + 1)
    fake_adb.fail_request("host:version", text)
    with pytest.raises(AdbError) as caught:
        client_for(fake_adb).server_version()
    assert str(caught.value).endswith(f": {'x' * LIMIT}")
    assert caught.value.details["message"] == text


def test_the_state_of_the_device_asked_for_is_escaped() -> None:
    with pytest.raises(AdbwireError) as caught:
        select_device([DeviceInfo(HOSTILE, HOSTILE)], HOSTILE)
    assert str(caught.value) == f"device {HOSTILE!r} is {SHOWN}"
    assert caught.value.details == {"serial": HOSTILE, "state": HOSTILE}


def test_the_devices_that_are_not_ready_are_escaped() -> None:
    found = [DeviceInfo(HOSTILE, "offline"), DeviceInfo("emulator-5554", HOSTILE)]
    with pytest.raises(AdbwireError) as caught:
        select_device(found, environ={})
    assert str(caught.value) == (
        f"no device is ready: {SHOWN} is offline, emulator-5554 is {SHOWN}"
    )


def new_device(server: FakeAdbServer, transport: int | None) -> BarePin:
    server.add_device(SERIAL)
    device = BarePin(adb_server=server.address)
    device._info = DeviceInfo(HOSTILE, "device", transport_id=transport)
    return device


def ask_to_stop(device: BarePin) -> None:
    device.set_pin_watch(lambda: True)
    device._stop_if_watched()


def ask_with_a_stale_epoch(device: BarePin) -> None:
    device._dispatch_guard(device._epoch - 1, None)()


# Every error of the pin that names the device.
NAMES_THE_DEVICE: dict[str, Callable[[BarePin], object]] = {
    "time_up": lambda device: _raise(device._time_up()),
    "guard": ask_with_a_stale_epoch,
    "changed": lambda device: _raise(device._changed()),
    "watch": ask_to_stop,
    "not_listed": lambda device: device.pin_transport(),
}


def _raise(error: Exception) -> None:
    raise error


@pytest.mark.parametrize("call", NAMES_THE_DEVICE.values(), ids=NAMES_THE_DEVICE.keys())
def test_the_pin_names_the_device_escaped(
    fake_adb: FakeAdbServer, call: Callable[[BarePin], object]
) -> None:
    device = new_device(fake_adb, 7)
    with pytest.raises(DeviceNotFoundError) as caught:
        call(device)
    assert SHOWN in str(caught.value)
    assert "\x1b" not in str(caught.value)
    assert caught.value.details["serial"] == HOSTILE


def test_a_device_without_a_transport_is_named_escaped(fake_adb: FakeAdbServer) -> None:
    device = new_device(fake_adb, None)
    with pytest.raises(AdbError) as caught:
        device.pin_transport()
    assert str(caught.value).startswith(f"adb reported no transport id for {SHOWN}, so")


def test_a_path_to_adb_is_shown_escaped(tmp_path: Path) -> None:
    missing = tmp_path / "no\x1b[2J\nadb.exe"
    with pytest.raises(ValueError, match="not an existing file") as caught:
        find_adb(missing)
    assert str(caught.value).endswith(r"no\x1b[2J\nadb.exe")
    with pytest.raises(AdbVariableError) as by_variable:
        find_adb(environ={"ADBWIRE_ADB": str(missing)})
    assert "\x1b" not in str(by_variable.value)
    assert by_variable.value.variable == "ADBWIRE_ADB"


def test_the_name_of_a_tool_variable_is_shown_escaped(tmp_path: Path) -> None:
    name = "TOOL\x1b[2J"
    with pytest.raises(AdbVariableError) as caught:
        find_adb(environ={name: str(tmp_path / "no-adb.exe")}, tool_variable=name)
    assert str(caught.value).startswith(r"TOOL\x1b[2J: not an existing file")
    assert caught.value.variable == name


def test_a_name_that_is_not_on_path_is_shown_escaped() -> None:
    with pytest.raises(ValueError, match="on PATH") as caught:
        find_adb("no\x1b[2Jadb.exe", environ={"PATH": ""})
    assert "\x1b" not in str(caught.value)


def test_no_message_of_the_pin_holds_the_serial_as_it_came() -> None:
    source = Path(pin.__file__).read_text(encoding="utf-8")
    assert "{self.serial" not in source
