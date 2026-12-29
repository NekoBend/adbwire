"""What the fake adb server does with ``exec:`` streams that a test leaves open.

The handler of such a stream waits for input that never comes. On Windows the
end of the test could then wait for minutes without a word.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from adbwire.adb import AdbClient, ServerAddress

from . import fake_adb_server
from .fake_adb_server import FakeAdbServer

if TYPE_CHECKING:
    from .fake_adb_server import Stream


def client_for(server: FakeAdbServer) -> AdbClient:
    return AdbClient(ServerAddress("127.0.0.1", server.port), timeout=5)


def _echo(stream: Stream) -> None:
    while (line := stream.read_line()) is not None:
        stream.send(line + b"\n")


def _streaming(server: FakeAdbServer) -> AdbClient:
    server.add_device("d1")
    server.on_stream("d1", "cat", _echo)
    return client_for(server)


def test_stop_names_the_streams_that_a_test_left_open(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(fake_adb_server, "_STREAM_GRACE", 0.05)
    server = FakeAdbServer()
    server.start()
    client = _streaming(server)
    left = [client.open_exec("d1", "cat"), client.open_exec("d1", "cat")]
    try:
        with pytest.raises(AssertionError, match="exec:cat on d1, exec:cat on d1"):
            server.stop()
        assert server._server is None  # stopped all the same
        assert server.handler_errors == []
    finally:
        for stream in left:
            stream.close()


def test_a_stream_ends_when_the_server_stops_without_a_shutdown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # As where a shutdown does not end a read that has begun.
    monkeypatch.setattr(fake_adb_server, "_STREAM_GRACE", 0.05)
    server = FakeAdbServer()
    server.start()
    stream = _streaming(server).open_exec("d1", "cat")
    try:
        with server._lock:
            server._connections.clear()
        server.stop(check=False)
    finally:
        stream.close()


def test_a_stream_that_is_closed_is_not_named() -> None:
    with FakeAdbServer() as server, _streaming(server).open_exec("d1", "cat") as stream:
        stream.send(b"a\n")
        assert stream.read_line() == b"a"


def test_an_open_stream_does_not_hide_the_error_of_a_test(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(fake_adb_server, "_STREAM_GRACE", 0.05)
    server = FakeAdbServer()
    server.start()
    with _streaming(server).open_exec("d1", "cat"):
        error = ZeroDivisionError()
        server.__exit__(type(error), error, None)  # raises nothing of its own
    assert server._server is None
