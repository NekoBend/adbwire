"""How an `ExecStream` ends a read that takes too long, and what it says about
a connection that the system reports as broken."""

from __future__ import annotations

import pytest

from adbwire import adb
from adbwire.adb import STREAM_RESET, ExecStream
from adbwire.errors import AdbError

START = 100.0


class _SlowSocket:
    """A socket on a clock of its own: each part arrives `gap` seconds after the
    one before, unless the socket's timeout ends first."""

    def __init__(self, parts: list[bytes], gap: float) -> None:
        self.parts = parts
        self.gap = gap
        self.now = START  # not 0: a duration must not pass for a time
        self.arrives = START + gap
        self.timeout = 5.0

    def perf_counter(self) -> float:
        return self.now

    def gettimeout(self) -> float:
        return self.timeout

    def settimeout(self, timeout: float) -> None:
        self.timeout = timeout

    def recv(self, _size: int) -> bytes:
        if self.arrives > self.now + self.timeout:
            self.now += self.timeout
            raise TimeoutError
        self.now = max(self.now, self.arrives)
        self.arrives = self.now + self.gap
        return self.parts.pop(0)


def slow_stream(
    monkeypatch: pytest.MonkeyPatch, parts: list[bytes]
) -> tuple[_SlowSocket, ExecStream]:
    sock = _SlowSocket(parts, gap=0.125)
    monkeypatch.setattr(adb, "time", sock)
    return sock, ExecStream(sock, "exec:x", 5.0)  # ty: ignore[invalid-argument-type]


def test_partial_reads_do_not_extend_a_read(monkeypatch: pytest.MonkeyPatch) -> None:
    sock, stream = slow_stream(monkeypatch, [b"a", b"b", b"c", b"d", b"\n"])
    with pytest.raises(AdbError) as caught:
        stream.read_line(timeout=0.5625)  # the line feed would come at 0.625
    assert (caught.value.details["reason"], caught.value.details["stage"]) == (
        "timeout",
        "output",
    )
    assert sock.parts == [b"\n"]
    assert sock.now - START == pytest.approx(0.5625)
    # The stream goes on: its own timeout is back, and nothing read is lost.
    assert sock.timeout == 5.0
    assert stream.read_line() == b"abcd"


def test_a_line_in_parts_is_read_within_the_time(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, stream = slow_stream(monkeypatch, [b"a", b"b", b"c", b"d", b"\n"])
    assert stream.read_line(timeout=0.75) == b"abcd"


class _StoppedClock:
    """So that a pause of the machine is no timeout."""

    def perf_counter(self) -> float:
        return START


@pytest.fixture
def _stopped_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(adb, "time", _StoppedClock())


class _BrokenSocket:
    """A socket whose reads and writes fail like the host system's."""

    def __init__(self, error: OSError) -> None:
        self.error = error

    def gettimeout(self) -> float:
        return 1.0

    def settimeout(self, _timeout: float) -> None:
        return None

    def recv(self, _size: int) -> bytes:
        raise self.error

    def sendall(self, _data: bytes) -> None:
        raise self.error

    def close(self) -> None:
        return None


def broken_stream(error: OSError) -> ExecStream:
    return ExecStream(_BrokenSocket(error), "exec:x", 1.0)  # ty: ignore[invalid-argument-type]


RESET_ERRORS = [
    ConnectionResetError(10054, "reset"),
    ConnectionAbortedError(10053, "aborted"),
    BrokenPipeError(32, "pipe"),
]


@pytest.mark.usefixtures("_stopped_clock")
@pytest.mark.parametrize("error", RESET_ERRORS, ids=lambda e: type(e).__name__)
def test_a_stream_that_resets_says_so_when_read_or_written(error: OSError) -> None:
    stream = broken_stream(error)
    with pytest.raises(AdbError) as read:
        stream.read_line()
    assert read.value.details["reason"] == STREAM_RESET
    with pytest.raises(AdbError) as write:
        stream.send(b"x")
    assert write.value.details["reason"] == STREAM_RESET


@pytest.mark.usefixtures("_stopped_clock")
def test_any_other_stream_error_keeps_no_reason() -> None:
    stream = broken_stream(OSError(5, "I/O error"))
    with pytest.raises(AdbError) as read:
        stream.read_line()
    assert "reason" not in read.value.details
    with pytest.raises(AdbError) as write:
        stream.send(b"x")
    assert "reason" not in write.value.details
