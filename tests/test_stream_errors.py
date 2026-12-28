"""How an `ExecStream` ends a read that takes too long, and what it says about
a connection that the system reports as broken."""

from __future__ import annotations

import time
from typing import TYPE_CHECKING

import pytest

from adbwire.adb import STREAM_RESET, AdbClient, ExecStream, ServerAddress
from adbwire.errors import AdbError

if TYPE_CHECKING:
    from .fake_adb_server import FakeAdbServer, Stream

SERIAL = "emulator-5554"


def test_partial_reads_do_not_extend_a_read(fake_adb: FakeAdbServer) -> None:
    def drip(stream: Stream) -> None:
        for _ in range(60):  # a byte every 0.05 s, never a line feed
            stream.send(b"x")
            stream._stop.wait(0.05)

    fake_adb.add_device(SERIAL)
    fake_adb.on_stream(SERIAL, "drip", drip)
    host, port = fake_adb.address.removeprefix("tcp:").rsplit(":", 1)
    client = AdbClient(ServerAddress(host, int(port)), timeout=5)
    with client.open_exec(SERIAL, "drip") as stream:
        started = time.perf_counter()
        with pytest.raises(AdbError):
            stream.read_line(timeout=0.4)
        assert time.perf_counter() - started < 1.0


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


@pytest.mark.parametrize("error", RESET_ERRORS, ids=lambda e: type(e).__name__)
def test_a_stream_that_resets_says_so_when_read_or_written(error: OSError) -> None:
    stream = broken_stream(error)
    with pytest.raises(AdbError) as read:
        stream.read_line()
    assert read.value.details["reason"] == STREAM_RESET
    with pytest.raises(AdbError) as write:
        stream.send(b"x")
    assert write.value.details["reason"] == STREAM_RESET


def test_any_other_stream_error_keeps_no_reason() -> None:
    stream = broken_stream(OSError(5, "I/O error"))
    with pytest.raises(AdbError) as read:
        stream.read_line()
    assert "reason" not in read.value.details
