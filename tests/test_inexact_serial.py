"""A device whose serial is not valid UTF-8 is not addressed by what is shown."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

import pytest

from adbwire.adb import AdbClient, DeviceInfo, ServerAddress
from adbwire.errors import DeviceNotFoundError, DeviceOfflineError, MultipleDevicesError
from adbwire.pin import _PinMixin
from adbwire.select import device_details, select_device

from .fake_adb_server import OKAY, frame

if TYPE_CHECKING:
    from .fake_adb_server import FakeAdbServer

SHOWN = "bad\ufffd"
INEXACT = DeviceInfo(SHOWN, "device", transport_id=7, serial_exact=False)
EXACT = replace(INEXACT, transport_id=8, serial_exact=True)
OTHER = DeviceInfo("emulator-5554", "device", transport_id=9)


@pytest.mark.parametrize("serial", [None, SHOWN])
@pytest.mark.parametrize("transport_id", [7, None])
def test_a_serial_that_is_not_exact_is_not_chosen(
    serial: str | None, transport_id: int | None
) -> None:
    found = replace(INEXACT, transport_id=transport_id)
    with pytest.raises(DeviceNotFoundError) as caught:
        select_device([found], serial, {})
    assert str(caught.value) == (
        f"device {SHOWN} cannot be chosen: its serial is not valid UTF-8, so a"
        " request by it could reach another device (AdbClient can reach it by its"
        " transport_id)"
    )
    assert caught.value.details == {
        "serial": SHOWN,
        "reason": "serial_not_exact",
        "transport_id": transport_id,
    }


def test_the_variable_does_not_choose_it_either() -> None:
    with pytest.raises(DeviceNotFoundError, match="cannot be chosen"):
        select_device([INEXACT, OTHER], None, {"ANDROID_SERIAL": SHOWN})


@pytest.mark.parametrize("listed", [[INEXACT, EXACT], [EXACT, INEXACT]])
def test_the_device_whose_serial_is_exactly_this_is_chosen(
    listed: list[DeviceInfo],
) -> None:
    assert select_device(listed, SHOWN, {}) is EXACT


def test_it_does_not_change_the_choice_of_others() -> None:
    assert select_device([INEXACT, OTHER], OTHER.serial, {}) is OTHER
    with pytest.raises(MultipleDevicesError):  # it still counts
        select_device([INEXACT, OTHER], None, {})
    with pytest.raises(DeviceOfflineError):  # its state comes first
        select_device([replace(INEXACT, state="offline")], SHOWN, {})


@pytest.fixture
def server(fake_adb: FakeAdbServer) -> FakeAdbServer:
    """A server that lists a device by bytes, beside one that looks the same."""
    listing = b"bad\xff                   device transport_id:7\n"
    fake_adb.send_raw("host:devices-l", OKAY + frame(listing))
    fake_adb.add_device("behind-7", transport_id=7)
    fake_adb.add_device(SHOWN, transport_id=8)
    fake_adb.on_shell("behind-7", "id", b"right\n")
    return fake_adb


@pytest.mark.parametrize("pin", [False, True])
def test_no_device_object_is_made_for_it(server: FakeAdbServer, pin: bool) -> None:  # noqa: FBT001
    with pytest.raises(DeviceNotFoundError, match="cannot be chosen"):
        _PinMixin(SHOWN, adb_server=server.address, start_server=False, pin=pin)
    assert server.requests == ["host:devices-l"]


def test_its_details_are_listed_and_nothing_is_sent_to_it(
    server: FakeAdbServer,
) -> None:
    (found,) = device_details(adb_server=server.address, start_server=False)
    assert (found.info, found.api_level, found.emulator) == (INEXACT, None, None)
    assert server.requests == ["host:devices-l"]


def test_the_client_reaches_it_by_its_transport_id(server: FakeAdbServer) -> None:
    host, port = server.address.removeprefix("tcp:").rsplit(":", 1)
    client = AdbClient(ServerAddress(host, int(port)))
    (found,) = client.devices()
    assert found == INEXACT
    answer = client.shell(found.serial, "id", transport_id=found.transport_id)
    assert answer == b"right\n"
    assert "host:transport-id:7" in server.requests
