"""A wrong argument of a request is refused before anything is contacted.

An error raised after the request went out would look as if the command had
not run. So each wrong value is tried against a server that must see no
connection and no request, and against one that is down, where neither a
connection nor ``adb start-server`` may be tried.
"""

from __future__ import annotations

import contextlib
import math
from array import array
from enum import Enum, IntEnum
from fractions import Fraction
from pathlib import PurePosixPath
from typing import TYPE_CHECKING

import pytest

from adbwire import adb
from adbwire.adb import DEFAULT_SERVER, AdbClient, ServerAddress
from adbwire.errors import AdbError, AdbServerUnavailableError

if TYPE_CHECKING:
    from collections.abc import Callable

    from .fake_adb_server import FakeAdbServer

    Request = Callable[[AdbClient], object]

SERIAL = "emulator-5554"
PATH = "/data/local/tmp/file"
TOO_LONG = "x" * 0x10000
NOT_UTF8 = "\udc80"


@pytest.fixture
def server(fake_adb: FakeAdbServer) -> FakeAdbServer:
    fake_adb.add_device(SERIAL)
    fake_adb.allow_sync(SERIAL)
    fake_adb.on_shell(SERIAL, "echo ok", b"ok\n")
    fake_adb.on_exec(SERIAL, "echo ok", b"ok\n")
    return fake_adb


def client_for(server: FakeAdbServer, timeout=2) -> AdbClient:
    host, port = server.address.removeprefix("tcp:").rsplit(":", 1)
    return AdbClient(ServerAddress(host, int(port)), timeout=timeout)


def shell(client: AdbClient, timeout=None) -> bytes:
    return client.shell(SERIAL, "echo ok", timeout=timeout)


def exec_out(client: AdbClient, timeout=None) -> bytes:
    return client.exec_out(SERIAL, "echo ok", timeout=timeout)


def open_exec(client: AdbClient, timeout=None) -> bytes | None:
    with client.open_exec(SERIAL, "echo ok", timeout=timeout) as stream:
        return stream.read_line()


def push(client: AdbClient, data=b"a", **wrong) -> None:
    client.push(SERIAL, PATH, data, **wrong)


def push_to(client: AdbClient, path) -> None:
    client.push(SERIAL, path, b"a")


class _ClaimsBytes:
    """Empty, and says it is bytes."""

    __class__ = bytes  # type: ignore[assignment]

    def __len__(self) -> int:
        return 0


class _ClaimsStr:
    """Says it is a str."""

    __class__ = str  # type: ignore[assignment]


def call_with(client: AdbClient, method: str, name: str, value: object) -> None:
    """Call `method` with one wrong value, and a right one for all others."""
    given: dict[str, object] = {"serial": SERIAL, name: value}
    if method == "push":
        given |= {"remote_path": PATH, "data": b"a"}
    else:
        given.setdefault("command", "echo ok")
    getattr(client, method)(**given)


WRONG_TIMES: dict[str, tuple[object, type[Exception]]] = {
    "negative": (-1, ValueError),
    "nan": (math.nan, ValueError),
    "text": ("1", TypeError),
    "inf": (math.inf, OverflowError),
    "huge": (1e30, OverflowError),
}
WRONG: dict[str, tuple[Request, type[Exception]]] = {
    **{
        f"{call.__name__}-timeout-{name}": (
            lambda client, call=call, value=value: call(client, value),
            error,
        )
        for call in (shell, exec_out, open_exec)
        for name, (value, error) in WRONG_TIMES.items()
        # For a stream, a time below 0 is one that is already over.
        if (call, name) != (open_exec, "negative")
    },
    "shell-too-long": (lambda c: c.shell(SERIAL, TOO_LONG), ValueError),
    "exec_out-too-long": (lambda c: c.exec_out(SERIAL, TOO_LONG), ValueError),
    "open_exec-too-long": (lambda c: c.open_exec(SERIAL, TOO_LONG), ValueError),
    "shell-not-utf8": (lambda c: c.shell(SERIAL, NOT_UTF8), UnicodeEncodeError),
    "exec_out-not-utf8": (lambda c: c.exec_out(SERIAL, NOT_UTF8), UnicodeEncodeError),
    "open_exec-not-utf8": (
        lambda c: c.open_exec(SERIAL, NOT_UTF8),
        UnicodeEncodeError,
    ),
    **{
        f"{method}-{name}-{type(value).__name__}": (
            lambda client, method=method, name=name, value=value: call_with(
                client, method, name, value
            ),
            TypeError,
        )
        for method in ("shell", "exec_out", "open_exec", "push")
        for name in ("serial", "command")
        for value in (123, b"true", None, ["true"], _ClaimsStr())
        if (method, name) != ("push", "command")
    },
    "serial-too-long": (lambda c: c.shell(TOO_LONG, "echo ok"), ValueError),
    "serial-not-utf8": (lambda c: c.shell(NOT_UTF8, "echo ok"), UnicodeEncodeError),
    "open_exec-serial-too-long": (
        lambda c: c.open_exec(TOO_LONG, "echo ok"),
        ValueError,
    ),
    "push-serial-too-long": (lambda c: c.push(TOO_LONG, PATH, b"a"), ValueError),
    "push-data-text": (lambda c: push(c, "abc"), TypeError),
    "push-data-none": (lambda c: push(c, None), TypeError),
    "push-data-empty-text": (lambda c: push(c, ""), TypeError),
    "push-data-empty-list": (lambda c: push(c, []), TypeError),
    "push-data-list": (lambda c: push(c, [1]), TypeError),
    "push-path-not-str": (lambda c: push_to(c, PurePosixPath(PATH)), TypeError),
    "push-data-array": (lambda c: push(c, array("B", [1])), TypeError),
    "push-data-dict": (lambda c: push(c, {0: b"a"}), TypeError),
    "push-data-claims-bytes": (lambda c: push(c, _ClaimsBytes()), TypeError),
    "push-path-claims-str": (lambda c: push_to(c, _ClaimsStr()), TypeError),
    "push-mtime-text": (lambda c: push(c, mtime="1"), TypeError),
    "push-mtime-float": (lambda c: push(c, mtime=1.5), TypeError),
    "push-mode-text": (lambda c: push(c, mode="1"), ValueError),
}


@pytest.mark.parametrize(("request_", "error"), WRONG.values(), ids=WRONG.keys())
def test_a_wrong_argument_reaches_no_server(
    server: FakeAdbServer,
    connections: list[object],
    request_: Request,
    error: type[Exception],
) -> None:
    client = client_for(server)
    with pytest.raises(error) as caught:
        request_(client)
    assert type(caught.value) is error
    assert (connections, server.requests) == ([], [])
    # The client is as good as before.
    assert shell(client) == b"ok\n"


@pytest.mark.parametrize(
    ("value", "error"),
    [*WRONG_TIMES.values(), (None, TypeError)],
    ids=[*WRONG_TIMES, "none"],
)
@pytest.mark.parametrize(
    "call",
    [shell, exec_out, open_exec, push, AdbClient.devices, AdbClient.server_version],
)
def test_a_client_with_a_wrong_timeout_reaches_no_server(
    server: FakeAdbServer,
    connections: list[object],
    call: Request,
    value: object,
    error: type[Exception],
) -> None:
    client = client_for(server, value)
    with pytest.raises(error) as caught:
        call(client)
    assert type(caught.value) is error
    assert (connections, server.requests) == ([], [])


@pytest.mark.parametrize(
    ("client_timeout", "request_", "error"),
    [
        *((2, *case) for case in WRONG.values()),
        *((value, shell, error) for value, error in WRONG_TIMES.values()),
        (None, shell, TypeError),
    ],
    ids=[*WRONG, *(f"client-{name}" for name in WRONG_TIMES), "client-none"],
)
def test_a_wrong_argument_starts_no_server(
    monkeypatch: pytest.MonkeyPatch,
    client_timeout,
    request_: Request,
    error: type[Exception],
) -> None:
    tried: list[str] = []

    def refuse(_client: AdbClient) -> None:
        tried.append("connect")
        raise ConnectionRefusedError

    def start(_client: AdbClient) -> adb._StartFailure:
        tried.append("start")
        return adb._StartFailure("not in a test")

    monkeypatch.setattr(AdbClient, "_open", refuse)
    monkeypatch.setattr(AdbClient, "_start_blocker", lambda _client: None)
    monkeypatch.setattr(AdbClient, "_run_start_server", start)
    with pytest.raises(error) as caught:
        request_(AdbClient(DEFAULT_SERVER, timeout=client_timeout))
    assert type(caught.value) is error
    assert tried == []


@pytest.mark.parametrize("timeout", [5, 5.5, True, None])
@pytest.mark.parametrize("call", [shell, exec_out, open_exec])
def test_a_usable_timeout_is_taken(
    server: FakeAdbServer, call: Callable[..., bytes | None], timeout: object
) -> None:
    assert (call(client_for(server), timeout) or b"").strip() == b"ok"


def test_a_stream_takes_what_can_be_added_to_a_time(server: FakeAdbServer) -> None:
    assert open_exec(client_for(server), Fraction(5)) == b"ok"


@pytest.mark.parametrize("call", [shell, exec_out, open_exec])
def test_the_system_says_which_large_timeout_it_takes(
    server: FakeAdbServer, call: Callable[..., bytes | None]
) -> None:
    timeout = 10**7  # more milliseconds than a C int holds (Windows)
    if _system_takes(timeout):
        assert (call(client_for(server), timeout) or b"").strip() == b"ok"
        return
    with pytest.raises(OverflowError):
        call(client_for(server), timeout)
    assert server.requests == []


def _system_takes(timeout: float) -> bool:
    with adb._new_socket(adb.socket.AF_INET) as sock:
        try:
            sock.settimeout(timeout)
        except OverflowError:
            return False
    return True


@pytest.mark.parametrize("timeout", [0, 0.0, -1, -math.inf])
def test_a_stream_with_no_time_left_is_opened_and_times_out(
    server: FakeAdbServer, timeout: float
) -> None:
    with pytest.raises(AdbError, match="timed out"):
        open_exec(client_for(server), timeout)
    assert server.requests == [f"host:transport:{SERIAL}", "exec:echo ok"]


def test_a_timeout_of_0_still_sends_the_command(server: FakeAdbServer) -> None:
    # Only what has already arrived is read, so the answer may be missed.
    with contextlib.suppress(AdbError):
        shell(client_for(server), 0)
    assert server.requests == [f"host:transport:{SERIAL}", "shell:echo ok"]


def test_a_timeout_that_cannot_be_checked_sends_nothing(
    server: FakeAdbServer, connections: list[object], monkeypatch: pytest.MonkeyPatch
) -> None:
    real = adb._new_socket
    asked: list[object] = []

    def none_at_first(family: adb.socket.AddressFamily) -> adb.socket.socket:
        asked.append(family)
        if len(asked) == 1:
            raise OSError(24, "Too many open files")
        return real(family)

    monkeypatch.setattr(adb, "_new_socket", none_at_first)
    monkeypatch.setattr(AdbClient, "_run_start_server", lambda _: pytest.fail("start"))
    with pytest.raises(AdbServerUnavailableError, match="unavailable") as caught:
        shell(client_for(server), math.nan)
    assert "Too many open files" in str(caught.value.details["reason"])
    assert (connections, server.requests, len(asked)) == ([], [], 1)


class _Claims(int):
    """A number that says it is as large and as small as asked."""

    def __ge__(self, _other: object) -> bool:
        return True

    def __le__(self, _other: object) -> bool:
        return True


class _IndexOnly:
    """Taken by ``settimeout``, but cannot be added to a clock reading."""

    def __index__(self) -> int:
        return 2


def test_the_value_counts_and_not_how_it_compares(
    server: FakeAdbServer, connections: list[object]
) -> None:
    with pytest.raises(ValueError, match="out of range"):
        shell(client_for(server), _Claims(-1))
    assert (connections, server.requests) == ([], [])


def test_a_number_by_index_alone_is_for_reading_only(
    server: FakeAdbServer, connections: list[object]
) -> None:
    with pytest.raises(TypeError):
        shell(client_for(server, _IndexOnly()))
    assert (connections, server.requests) == ([], [])
    assert shell(client_for(server), _IndexOnly()) == b"ok\n"


@pytest.mark.parametrize(
    ("port", "error"),
    [
        (0, ValueError),
        (65536, ValueError),
        (-1, ValueError),
        ("5037", TypeError),
        (5037.0, TypeError),
        (True, TypeError),
        (None, TypeError),
    ],
)
def test_a_server_address_needs_a_port_from_1_to_65535(port, error) -> None:
    with pytest.raises(error):
        ServerAddress("127.0.0.1", port)


@pytest.mark.parametrize("host", [5, None, b"127.0.0.1"])
def test_a_server_address_needs_a_text_host(host) -> None:
    with pytest.raises(TypeError):
        ServerAddress(host, 5037)


@pytest.mark.parametrize("port", [1, 5037, 65535])
def test_a_server_address_takes_every_usable_port(port) -> None:
    assert ServerAddress("127.0.0.1", port).port == port


def test_a_port_is_checked_by_its_value_not_by_how_it_compares() -> None:
    with pytest.raises(ValueError, match="70000"):
        ServerAddress("127.0.0.1", _Claims(70000))
    address = ServerAddress("127.0.0.1", _Refuses(5037))
    assert type(address.port) is int
    assert address == ServerAddress("127.0.0.1", 5037)


def test_a_host_that_claims_to_be_a_str_is_refused() -> None:
    with pytest.raises(TypeError):
        ServerAddress(_ClaimsStr(), 5037)  # ty: ignore[invalid-argument-type]


class _Refuses(int):
    """A number that says it is neither as large nor as small as asked."""

    def __ge__(self, _other: object) -> bool:
        return False

    def __le__(self, _other: object) -> bool:
        return False

    def __eq__(self, _other: object) -> bool:
        return True

    __hash__ = int.__hash__


class _Port(IntEnum):
    ADB = 5037


def test_a_server_address_takes_a_named_port() -> None:
    assert str(ServerAddress("127.0.0.1", _Port.ADB)) == "tcp:127.0.0.1:5037"


def test_wrong_push_arguments_do_not_reach_the_last_check(
    server: FakeAdbServer,
) -> None:
    called: list[bool] = []
    client = client_for(server)
    for path, data in ((PATH, ""), (None, b"a")):
        with pytest.raises(TypeError):
            client.push(SERIAL, path, data, _before_send=lambda: called.append(True))  # ty: ignore[invalid-argument-type]
    assert called == []


def test_a_wrong_serial_is_refused_beside_a_transport_id(
    server: FakeAdbServer, connections: list[object]
) -> None:
    with pytest.raises(TypeError, match="serial must be a string, not int"):
        client_for(server).shell(123, "echo ok", transport_id=7)  # ty: ignore[invalid-argument-type]
    assert (connections, server.requests) == ([], [])


class _Command(str, Enum):  # noqa: UP042 - it formats itself as its name
    OK = "echo ok"


class _Serial(str, Enum):  # noqa: UP042
    DEVICE = SERIAL


def test_a_str_subclass_is_sent_as_its_text(server: FakeAdbServer) -> None:
    assert client_for(server).shell(_Serial.DEVICE, _Command.OK) == b"ok\n"
    assert server.requests == [f"host:transport:{SERIAL}", "shell:echo ok"]


@pytest.mark.parametrize("value", ["false", "", 0, 1, None])
def test_a_client_takes_only_a_bool_as_start_server(value: object) -> None:
    with pytest.raises(TypeError, match="start_server must be a bool, not "):
        AdbClient(DEFAULT_SERVER, start_server=value)  # ty: ignore[invalid-argument-type]


@pytest.mark.parametrize("method", ["shell", "open_exec"])
def test_a_refused_transport_names_the_serial_as_it_was_sent(
    server: FakeAdbServer, method: str
) -> None:
    server.fail_request(f"host:transport:{SERIAL}", "protocol fault")
    with pytest.raises(AdbError) as caught:
        getattr(client_for(server), method)(_Serial.DEVICE, "echo ok")
    assert caught.value.details["request"] == f"host:transport:{SERIAL}"


@pytest.mark.parametrize("method", ["shell", "open_exec", "push"])
@pytest.mark.parametrize("transport_id", [None, 7])
def test_a_wrong_serial_does_not_reach_the_last_check(
    server: FakeAdbServer, method: str, transport_id: int | None
) -> None:
    called: list[bool] = []
    rest = (PATH, b"a") if method == "push" else ("echo ok",)
    with pytest.raises(TypeError, match="serial must be a string"):
        getattr(client_for(server), method)(
            123,
            *rest,
            transport_id=transport_id,
            _before_send=lambda: called.append(True),
        )
    assert (called, server.requests) == ([], [])


def test_a_refused_transport_id_names_the_request_that_was_sent(
    server: FakeAdbServer,
) -> None:
    server.fail_request("host:transport-id:7", "protocol fault")
    with pytest.raises(AdbError) as caught:
        client_for(server).shell(SERIAL, "echo ok", transport_id=7)
    assert caught.value.details["request"] == "host:transport-id:7"


class _Path(str, Enum):  # noqa: UP042 - it formats itself as its name
    FILE = PATH


def test_push_sends_the_text_of_a_str_subclass_as_path(server: FakeAdbServer) -> None:
    server.allow_sync(SERIAL)
    client_for(server).push(SERIAL, _Path.FILE, b"a")
    assert [push.path for push in server.pushes] == [PATH]
