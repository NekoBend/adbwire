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
    MAX_REQUEST,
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

    def __repr__(self) -> str:
        return "other"

    def __format__(self, spec: str) -> str:
        return "other"

    def lower(self) -> str:
        return "other"

    def encode(self, *_args: str, **_named: str) -> bytes:
        return b"other"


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


def test_a_request_that_is_too_long_names_its_length_and_the_limit() -> None:
    with pytest.raises(ValueError, match="too long") as caught:
        encode_request("x" * 0x10000)
    assert str(caught.value) == (
        "request is too long for the adb protocol: 65536 bytes, at most 65535"
    )
    with pytest.raises(ValueError, match="65538 bytes, at most 65535"):
        encode_request("\u3042" * 21846)  # counted as UTF-8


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
    assert caught.value.details == {"reason": "invalid_length", "raw": raw.hex()}


def test_the_two_statuses() -> None:
    assert parse_status(b"OKAY") is True
    assert parse_status(b"FAIL") is False


@pytest.mark.parametrize("raw", [b"", b"OKA", b"okay", b"FAIL0", b"\0\0\0\0"])
def test_any_other_status_is_an_error(raw: bytes) -> None:
    with pytest.raises(AdbError, match="unknown status") as caught:
        parse_status(raw)
    assert caught.value.details == {"reason": "invalid_status", "raw": raw.hex()}


NOT_FOUND = "device 'LAB' not found"
OFFLINE = "device 'LAB' is offline"
UNAUTHORIZED = "device 'LAB' is unauthorized"
# (text of the FAIL, class of the error, its message)
REFUSALS = [
    ("device 'LAB' not found", DeviceNotFoundError, NOT_FOUND),
    ("no devices/emulators found", DeviceNotFoundError, NOT_FOUND),
    ("no device with transport id '7'", DeviceNotFoundError, NOT_FOUND),
    ("no devices found", DeviceNotFoundError, NOT_FOUND),
    ("device not found", DeviceNotFoundError, NOT_FOUND),
    ("device 'a\nb' not found", DeviceNotFoundError, NOT_FOUND),
    ("device offline", DeviceOfflineError, OFFLINE),
    ("device offline (transport offline)", DeviceOfflineError, OFFLINE),
    (
        "device unauthorized.\nThis adb server's $ADB_VENDOR_KEYS is not set",
        DeviceUnauthorizedError,
        UNAUTHORIZED,
    ),
    # The serial in the text may hold another of the words.
    ("device 'offline-unauthorized' not found", DeviceNotFoundError, NOT_FOUND),
    *(
        (text, AdbError, f"adb server refused the request: {text}")
        for text in (
            "device still authorizing",
            "device still connecting",
            "more than one device/emulator",
            "more than one device with serial offline",
            "no emulators found",
            "closed",
            # About something else than the device.
            "listener 'tcp:5000' not found",
            "service 'x' not found",
            "the other device offline",
            "cannot read: unauthorized",
            "",
        )
    ),
]


def details_of(text: str, kind: type[AdbwireError]) -> dict[str, object]:
    if kind is AdbError:
        return {"request": "host:transport:LAB", "message": text}
    return {"serial": "LAB", "message": text}


@pytest.mark.parametrize(("text", "kind", "message"), REFUSALS)
def test_the_error_of_a_refusal(
    text: str, kind: type[AdbwireError], message: str
) -> None:
    error = refusal("host:transport:LAB", text, "LAB")
    assert (type(error), str(error)) == (kind, message)
    assert error.details == details_of(text, kind)


@pytest.mark.parametrize(("text", "kind", "message"), REFUSALS)
def test_the_client_raises_the_same_error(
    fake_adb, text: str, kind: type[AdbwireError], message: str
) -> None:
    fake_adb.fail_request("host:transport:LAB", text)
    client = AdbClient(ServerAddress("127.0.0.1", fake_adb.port), start_server=False)
    with pytest.raises(AdbwireError) as caught:
        client.shell("LAB", "true")
    assert (type(caught.value), str(caught.value)) == (kind, message)
    assert caught.value.details == details_of(text, kind)


@pytest.mark.parametrize("text", [text for text, _, _ in REFUSALS])
def test_a_refusal_without_a_serial_names_no_device(text: str) -> None:
    error = refusal("host:version", text)
    assert type(error) is AdbError
    assert error.details == {"request": "host:version", "message": text}


def test_control_characters_of_a_refusal_are_escaped_in_the_message_only() -> None:
    error = refusal("host:x", "a\x1b[2Jb")
    assert str(error) == "adb server refused the request: a\\x1b[2Jb"
    assert error.details["message"] == "a\x1b[2Jb"


@pytest.mark.parametrize("values", [(7, "x", "s"), ("x", b"x", "s"), ("x", "x", 7)])
def test_a_refusal_takes_only_strings(values) -> None:
    with pytest.raises(TypeError, match="must be a string"):
        refusal(*values)


def test_a_refusal_takes_a_subclass_of_str_for_what_it_is() -> None:
    error = refusal(Loud("host:x"), Loud("device offline"), Loud("LAB"))
    assert (type(error), str(error)) == (DeviceOfflineError, OFFLINE)
    assert error.details == {"serial": "LAB", "message": "device offline"}
    assert {type(value) for value in error.details.values()} == {str}
    error = refusal(Loud("host:x"), Loud("closed"))
    assert str(error) == "adb server refused the request: closed"
    assert error.details == {"request": "host:x", "message": "closed"}
    assert {type(value) for value in error.details.values()} == {str}


def test_only_the_choice_of_the_device_can_say_that_it_is_missing(fake_adb) -> None:
    fake_adb.add_device("LAB")
    client = AdbClient(ServerAddress("127.0.0.1", fake_adb.port), start_server=False)
    fake_adb.fail_request("shell:true", "device not found")
    with pytest.raises(AdbError):
        client.shell("LAB", "true")
    fake_adb.fail_request("host:transport:LAB", "device not found")
    with pytest.raises(DeviceNotFoundError):
        client.shell("LAB", "true")


def test_the_requests() -> None:
    assert DEVICES_REQUEST == "host:devices-l"
    assert MAX_REQUEST == 65535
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
    assert type(parse_features(raw)) is frozenset


def test_an_answer_read_with_these_rules_alone() -> None:
    listed = b"LAB  device model:Pixel\n"
    answer = b"OKAY" + b"%04x" % len(listed) + listed
    assert parse_status(answer[:4])
    length = parse_length(answer[4:8])
    (device,) = parse_devices(answer[8 : 8 + length])
    assert (device.serial, device.model) == ("LAB", "Pixel")
