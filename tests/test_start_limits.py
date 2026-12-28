"""The limits that a caller sets for starting the adb server, and what the
error says when no server comes up."""

from __future__ import annotations

import math
import subprocess
from typing import TYPE_CHECKING

import pytest

from adbwire import adb
from adbwire.adb import DEFAULT_SERVER, MAX_START_TIMEOUT, AdbClient
from adbwire.errors import AdbServerUnavailableError

if TYPE_CHECKING:
    from pathlib import Path

ADB_NAME = "adb.exe"  # taken on every system


class _World:
    """A clock, an adb and a server that never listens.

    adb takes `takes` seconds, or is stopped at its timeout; each look for the
    server takes `look` seconds, or as long as it is given.
    """

    def __init__(self, takes: float, look: float = 0.0, status: int = 0) -> None:
        self.now = 1000.0
        self.takes = takes
        self.look = look
        self.status = status
        self.given: list[object] = []
        self.looks: list[float | None] = []
        self.stderr = b"* daemon not running\n"
        self.pauses: list[float] = []
        self.trace: list[str] = []

    def monotonic(self) -> float:
        return self.now

    def perf_counter(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.pauses.append(seconds)
        self.trace.append("pause")
        self.now += seconds

    def run(
        self, args: list[str], **kwargs: object
    ) -> subprocess.CompletedProcess[bytes]:
        limit = kwargs["timeout"]
        assert isinstance(limit, int | float)
        self.given.append(limit)
        self.trace.append("adb")
        if self.takes > limit:
            self.now += limit
            raise subprocess.TimeoutExpired(args, limit, b"", self.stderr)
        self.now += self.takes
        return subprocess.CompletedProcess(args, self.status, b"", self.stderr)

    def open(self, timeout: float | None = None) -> None:
        self.looks.append(timeout)
        self.trace.append("look")
        self.now += self.look if timeout is None else min(self.look, timeout)
        raise ConnectionRefusedError


def ask(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, world: _World, **limits: object
) -> AdbServerUnavailableError:
    monkeypatch.setattr(adb, "time", world)
    monkeypatch.setattr(adb.subprocess, "run", world.run)
    for name in ("ANDROID_ADB_SERVER_ADDRESS", "ADB_SERVER_SOCKET"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.delenv("ANDROID_ADB_SERVER_PORT", raising=False)
    client = AdbClient(DEFAULT_SERVER, adb_path=tmp_path / ADB_NAME, **limits)  # ty: ignore[invalid-argument-type]
    monkeypatch.setattr(client, "_open", world.open)
    with pytest.raises(AdbServerUnavailableError) as caught:
        client.devices()
    return caught.value


def test_without_a_limit_adb_has_30_seconds_and_the_server_5(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    world = _World(takes=29)
    ask(monkeypatch, tmp_path, world)
    assert world.given == [30]
    assert world.now - 1000 == pytest.approx(34, abs=0.11)  # one pause more
    assert set(world.pauses) == {adb.START_RETRY_INTERVAL}
    assert set(world.looks) == {None}
    # A look before adb, then looks and pauses in turn, with a look at the end.
    pauses = len(world.pauses)
    assert pauses in (50, 51)  # 5 seconds of 0.1, summed as floats
    assert world.trace == ["look", "adb", "look", *["pause", "look"] * pauses]


@pytest.mark.parametrize("takes", [0, 7, 19.9, 19.96])
def test_one_limit_covers_adb_and_the_wait_for_the_server(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, takes: float
) -> None:
    world = _World(takes)
    ask(monkeypatch, tmp_path, world, start_timeout=20)
    assert world.given == [20]
    assert world.now - 1000 == pytest.approx(20, abs=1e-6)
    assert max(world.pauses) <= adb.START_RETRY_INTERVAL
    assert world.looks[-1] == pytest.approx(0, abs=1e-6)  # one at the very end


def test_a_look_for_the_server_does_not_outlast_the_limit(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    world = _World(takes=1, look=8)
    ask(monkeypatch, tmp_path, world, start_timeout=5)
    # The first look, before the start, has the client's timeout.
    assert world.now - 1000 == pytest.approx(8 + 5, abs=1e-6)


@pytest.mark.parametrize("takes", [5, 6])
def test_an_adb_that_uses_up_the_limit(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, takes: float
) -> None:
    world = _World(takes, look=8)
    ask(monkeypatch, tmp_path, world, start_timeout=5)
    # One more look when adb ended, none when it was stopped.
    assert len(world.looks) == (2 if takes == 5 else 1)
    assert world.now - 1000 == pytest.approx(8 + 5, abs=1e-6)


def test_an_adb_that_ends_well_without_a_server_is_described(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    error = ask(monkeypatch, tmp_path, _World(takes=1))
    assert "did not come up" in str(error.details["reason"])
    assert error.details["start_exit_status"] == 0
    assert error.details["start_output"] == "* daemon not running"
    assert "daemon" not in error.message


def test_what_an_adb_that_was_stopped_printed_is_kept(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    error = ask(monkeypatch, tmp_path, _World(takes=99))
    assert "could not run" in str(error.details["reason"])
    assert "start_exit_status" not in error.details
    assert error.details["start_output"] == "* daemon not running"


@pytest.mark.parametrize(("limit", "kept"), [(None, 200), (0, 0), (2000, 2000)])
def test_the_length_of_the_output_can_be_chosen(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, limit: int | None, kept: int
) -> None:
    world = _World(takes=1, status=1)
    world.stderr = b"x" * 5000
    limits = {} if limit is None else {"start_output_limit": limit}
    error = ask(monkeypatch, tmp_path, world, **limits)
    assert len(str(error.details.get("start_output", ""))) == kept


@pytest.mark.parametrize(
    ("name", "value", "error"),
    [
        ("start_timeout", 0, ValueError),
        ("start_timeout", -1, ValueError),
        ("start_timeout", math.nan, ValueError),
        ("start_timeout", math.inf, ValueError),
        ("start_timeout", MAX_START_TIMEOUT + 1, ValueError),
        ("start_timeout", "20", TypeError),
        ("start_timeout", True, TypeError),
        ("start_output_limit", -1, ValueError),
        ("start_output_limit", 1.5, TypeError),
        ("start_output_limit", None, TypeError),
        ("start_output_limit", True, TypeError),
    ],
)
def test_a_wrong_limit_is_refused_when_the_client_is_made(
    name: str, value: object, error: type[Exception]
) -> None:
    with pytest.raises(error, match=name):
        AdbClient(DEFAULT_SERVER, **{name: value})  # ty: ignore[invalid-argument-type]


@pytest.mark.parametrize("status", [0, 1])
def test_a_server_that_comes_up_is_used_with_the_timeout_of_the_client(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, status: int
) -> None:
    world = _World(takes=3, status=status)
    monkeypatch.setattr(adb, "time", world)
    monkeypatch.setattr(adb.subprocess, "run", world.run)
    monkeypatch.setattr(adb, "start_blocked_by_environment", lambda: False)
    given: list[float] = []

    class _Sock:
        timeout: float | None = None
        closed = False

        def settimeout(self, timeout: float) -> None:
            self.timeout = timeout

        def setsockopt(self, *_args: object) -> None:
            return None

        def close(self) -> None:
            self.closed = True

    def connect(sock: _Sock, _address: object, timeout: float) -> None:
        given.append(timeout)
        sock.settimeout(timeout)
        if len(given) == 1:
            raise ConnectionRefusedError

    monkeypatch.setattr(adb, "_new_socket", lambda _family: _Sock())
    monkeypatch.setattr(adb, "_connect_sliced", connect)
    client = AdbClient(
        DEFAULT_SERVER, adb_path=tmp_path / ADB_NAME, timeout=9, start_timeout=5
    )
    sock = client._connect()
    assert given == [9, pytest.approx(2)]  # what is left of the 5 seconds
    assert isinstance(sock, _Sock)
    assert (sock.timeout, sock.closed) == (9, False)
    assert client._start_without_server is None  # what adb printed is not kept


def test_a_second_request_after_a_failed_start_runs_no_adb(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    world = _World(takes=1)
    monkeypatch.setattr(adb, "time", world)
    monkeypatch.setattr(adb.subprocess, "run", world.run)
    monkeypatch.setattr(adb, "start_blocked_by_environment", lambda: False)
    client = AdbClient(DEFAULT_SERVER, adb_path=tmp_path / ADB_NAME)
    monkeypatch.setattr(client, "_open", world.open)
    with pytest.raises(AdbServerUnavailableError) as first:
        client.devices()
    assert client._start_without_server is None
    with pytest.raises(AdbServerUnavailableError) as second:
        client.devices()
    assert "start_output" in first.value.details
    assert not {"start_output", "start_exit_status"} & set(second.value.details)
    assert len(world.given) == 1


@pytest.mark.parametrize(
    ("stderr", "stdout", "kept"),
    [(None, None, None), (None, b"out", "out"), (b"err", None, "err")],
)
def test_an_adb_that_was_stopped_may_have_printed_nothing(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    stderr: bytes | None,
    stdout: bytes | None,
    kept: str | None,
) -> None:
    world = _World(takes=99)

    def stopped(args: list[str], **_kwargs: object) -> None:
        raise subprocess.TimeoutExpired(args, 30, stdout, stderr)

    monkeypatch.setattr(world, "run", stopped)
    error = ask(monkeypatch, tmp_path, world)
    assert error.details.get("start_output") == kept
