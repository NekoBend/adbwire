"""The rules of the adb server's protocol in `adbwire.wire`, and that the
blocking client follows the same ones."""

from __future__ import annotations

import pytest

from adbwire.adb import AdbClient, ServerAddress, parse_devices
from adbwire.errors import (
    AdbError,
    AdbwireError,
    DeviceNotFoundError,
    DeviceOfflineError,
    DeviceUnauthorizedError,
)
from adbwire.wire import (
    DEVICES_REQUEST,
    encode_request,
    features_request,
    parse_features,
    parse_length,
    parse_status,
    refusal,
    transport_request,
)


class Loud(str):
    """Writes itself another way than it is."""

    __slots__ = ()

    def __str__(self) -> str:
        return "other"

    __format__ = None  # an f-string would fail


@pytest.mark.parametrize(
    ("request_text", "sent"),
    [
        ("host:version", b"000chost:version"),
        ("", b"0000"),
        ("\u00e9\u3042", b"0005\xc3\xa9\xe3\x81\x82"),  # the length counts bytes
        ("x" * 0xABCD, b"abcd" + b"x" * 0xABCD),
        ("x" * 0xFFFF, b"ffff" + b"x" * 0xFFFF),
        (Loud("host:x"), b"0006host:x"),
    ],
    ids=["plain", "empty", "utf-8", "lowercase", "longest", "subclass"],
)
def test_a_request_is_its_length_and_its_text(request_text: str, sent: bytes) -> None:
    assert encode_request(request_text) == sent


@pytest.mark.parametrize(
    "text", ["x" * 0x10000, "\u3042" * 21846, "\ud800"], ids=["long", "bytes", "lone"]
)
def test_a_request_that_cannot_be_sent_is_refused(text: str) -> None:
    with pytest.raises(ValueError, match=r"too long|surrogates"):
        encode_request(text)


@pytest.mark.parametrize("make", [encode_request, transport_request, features_request])
@pytest.mark.parametrize("value", [b"x", None, 7])
def test_what_is_no_string_is_refused(make, value: object) -> None:
    with pytest.raises(TypeError, match="must be a string"):
        make(value)


@pytest.mark.parametrize(
    ("raw", "length"), [(b"0000", 0), (b"00ff", 255), (b"FfFf", 65535)]
)
def test_a_length_is_four_hexadecimal_digits(raw: bytes, length: int) -> None:
    assert parse_length(raw) == length


@pytest.mark.parametrize(
    "raw",
    [b"", b"fff", b"00000", b"+0ff", b" 0ff", b"0x1f", b"0_1f", b"00f\n", b"OKAY"],
)
def test_any_other_length_is_an_error(raw: bytes) -> None:
    with pytest.raises(AdbError, match="invalid length") as caught:
        parse_length(raw)
    assert caught.value.details == {"reason": "invalid_length", "length": raw.hex()}


def test_the_two_statuses() -> None:
    assert parse_status(b"OKAY") is True
    assert parse_status(b"FAIL") is False


@pytest.mark.parametrize("raw", [b"", b"OKA", b"okay", b"FAIL0", b"\0\0\0\0"])
def test_any_other_status_is_an_error(raw: bytes) -> None:
    with pytest.raises(AdbError, match="unknown status") as caught:
        parse_status(raw)
    assert caught.value.details == {"reason": "invalid_status", "status": raw.hex()}


REFUSALS = [
    ("device 'LAB' not found", DeviceNotFoundError),
    ("no devices/emulators found", DeviceNotFoundError),
    ("no device with transport id '7'", DeviceNotFoundError),
    ("device offline", DeviceOfflineError),
    ("device offline (transport offline)", DeviceOfflineError),
    (
        "device unauthorized.\nThis adb server's $ADB_VENDOR_KEYS is not set",
        DeviceUnauthorizedError,
    ),
    # The serial in the text may hold another of the words.
    ("device 'offline-unauthorized' not found", DeviceNotFoundError),
    ("device still authorizing", AdbError),
    ("device still connecting", AdbError),
    ("more than one device/emulator", AdbError),
    ("closed", AdbError),
    ("", AdbError),
]


@pytest.mark.parametrize(("message", "kind"), REFUSALS)
def test_the_kind_of_a_refusal(message: str, kind: type[AdbwireError]) -> None:
    error = refusal("host:transport:LAB", message, "LAB")
    assert type(error) is kind
    assert error.details["message"] == message
    if kind is AdbError:
        assert error.details["request"] == "host:transport:LAB"
    else:
        assert error.details["serial"] == "LAB"


@pytest.mark.parametrize("message", [message for message, _ in REFUSALS])
def test_a_refusal_without_a_serial_names_no_device(message: str) -> None:
    error = refusal("host:version", message)
    assert type(error) is AdbError
    assert error.details == {"request": "host:version", "message": message}


@pytest.mark.parametrize(("message", "kind"), REFUSALS)
def test_the_client_reads_a_refusal_the_same_way(
    fake_adb, message: str, kind: type[AdbwireError]
) -> None:
    fake_adb.fail_request(transport_request("LAB"), message)
    client = AdbClient(ServerAddress("127.0.0.1", fake_adb.port), start_server=False)
    with pytest.raises(AdbwireError) as caught:
        client.shell("LAB", "true")
    expected = refusal(transport_request("LAB"), message, "LAB")
    assert type(caught.value) is kind
    assert (str(caught.value), caught.value.details) == (
        str(expected),
        expected.details,
    )


def test_control_characters_of_a_refusal_are_escaped_in_the_message_only() -> None:
    error = refusal("host:x", "a\x1b[2Jb")
    assert "\x1b" not in str(error)
    assert error.details["message"] == "a\x1b[2Jb"


def test_the_requests() -> None:
    assert DEVICES_REQUEST == "host:devices-l"
    assert transport_request("LAB:5555") == "host:transport:LAB:5555"
    assert features_request("LAB:5555") == "host-serial:LAB:5555:features"
    assert transport_request(Loud("LAB")) == "host:transport:LAB"
    assert features_request(Loud("LAB")) == "host-serial:LAB:features"


@pytest.mark.parametrize(
    ("raw", "features"),
    [
        (b"shell_v2,cmd,stat_v2", {"shell_v2", "cmd", "stat_v2"}),
        (b"", set()),
        (b"shell_v2\n", {"shell_v2"}),
        (b",cmd,,", {"cmd"}),
        (b"cmd,\xff", {"cmd", "\ufffd"}),
    ],
)
def test_the_features_of_a_device(raw: bytes, features: set[str]) -> None:
    assert parse_features(raw) == features


def test_an_answer_read_with_these_rules_alone() -> None:
    listed = b"LAB  device model:Pixel\n"
    answer = b"OKAY" + b"%04x" % len(listed) + listed
    assert parse_status(answer[:4])
    length = parse_length(answer[4:8])
    (device,) = parse_devices(answer[8 : 8 + length])
    assert (device.serial, device.model) == ("LAB", "Pixel")
