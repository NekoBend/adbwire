"""What the fake adb server does with ``exec:`` streams that a test leaves open.

The handler of such a stream waits for input that never comes. On Windows the
end of the test could then wait for minutes without a word.
"""

from __future__ import annotations

import contextlib
import socket
import threading
from typing import TYPE_CHECKING

import pytest

from adbwire.adb import AdbClient, ServerAddress

from . import fake_adb_server
from .fake_adb_server import FakeAdbServer

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from .fake_adb_server import Stream


@pytest.fixture(autouse=True)
def _short_waits(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(fake_adb_server, "_STREAM_GRACE", 0.1)
    monkeypatch.setattr(fake_adb_server, "_JOIN_LIMIT", 5.0)


@pytest.fixture
def server() -> Iterator[FakeAdbServer]:
    """A running server; the test stops it."""
    fake = FakeAdbServer()
    fake.start()
    fake.add_device("d1")
    try:
        yield fake
    finally:
        fake._stop_and_report()


def client_for(server: FakeAdbServer) -> AdbClient:
    return AdbClient(ServerAddress("127.0.0.1", server.port), timeout=5)


def problems_of_stop(server: FakeAdbServer) -> list[str]:
    """What the stop reports; the test fails when it does not come back."""
    found: list[list[str]] = []
    thread = threading.Thread(
        target=lambda: found.append(server._stop_and_report()), daemon=True
    )
    thread.start()
    thread.join(20)
    assert found, "the server did not stop"
    return found[0]


def echo(stream: Stream) -> None:
    while (line := stream.read_line()) is not None:
        stream.send(line + b"\n")


def waits_for(event: threading.Event) -> Callable[[Stream], None]:
    """A handler that reads nothing and ends when `event` is set."""

    def handler(_stream: Stream) -> None:
        event.wait(20)

    return handler


def wait_long(stream: Stream) -> None:
    stream.wait_byte(1000)


@pytest.mark.parametrize("handler", [echo, wait_long])
def test_stop_names_the_streams_that_a_test_left_open(
    server: FakeAdbServer, handler: Callable[[Stream], None]
) -> None:
    server.on_stream("d1", "cat", handler)
    client = client_for(server)
    with contextlib.ExitStack() as left:
        left.callback(client.open_exec("d1", "cat").close)
        left.callback(client.open_exec("d1", "cat").close)
        name = "a stream was left open (the test has to close it): exec:cat on d1"
        assert problems_of_stop(server) == [name, name]
        assert server._server is None  # stopped all the same
        assert server.handler_errors == []


@pytest.mark.parametrize("handler", [echo, wait_long])
def test_a_handler_ends_also_when_a_shutdown_does_not_wake_it(
    server: FakeAdbServer, handler: Callable[[Stream], None]
) -> None:
    server.on_stream("d1", "cat", handler)
    with contextlib.closing(client_for(server).open_exec("d1", "cat")):
        with server._lock:
            server._connections.clear()  # so that no shutdown reaches it
        assert len(problems_of_stop(server)) == 1


def test_a_client_that_never_asks_does_not_hold_the_stop(server: FakeAdbServer) -> None:
    with socket.create_connection(("127.0.0.1", server.port), timeout=5) as sock:
        sock.sendall(b"00")  # half of a header
        with server._lock:
            server._connections.clear()
        assert problems_of_stop(server) == []


def test_a_handler_that_does_not_end_is_named(
    server: FakeAdbServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(fake_adb_server, "_JOIN_LIMIT", 0.1)
    released = threading.Event()
    server.on_stream("d1", "cat", waits_for(released))
    try:
        client_for(server).open_exec("d1", "cat").close()
        (problem,) = problems_of_stop(server)
        assert problem.startswith("a handler did not end: ")
    finally:
        released.set()


def test_a_stream_whose_handler_is_late_is_not_called_open(
    server: FakeAdbServer,
) -> None:
    # The client has closed it; the handler goes on until the server stops.
    server.on_stream("d1", "cat", waits_for(server._stop))
    client_for(server).open_exec("d1", "cat").close()
    assert problems_of_stop(server) == []


def test_a_stream_that_the_device_aborted_is_not_called_open(
    server: FakeAdbServer,
) -> None:
    def abort(stream: Stream) -> None:
        stream.abort()
        stream._stop.wait(20)

    server.on_stream("d1", "cat", abort)
    with contextlib.closing(client_for(server).open_exec("d1", "cat")):
        assert problems_of_stop(server) == []


def test_no_stream_is_served_once_the_stop_has_begun(server: FakeAdbServer) -> None:
    server.on_stream("d1", "cat", echo)
    server._closing = True
    with pytest.raises(Exception, match="closed the connection"):
        client_for(server).open_exec("d1", "cat")
    assert problems_of_stop(server) == []


def test_reads_keep_the_timeout_of_the_socket() -> None:
    left, right = socket.socketpair()
    with left, right:
        left.settimeout(0.2)
        with pytest.raises(TimeoutError):
            fake_adb_server._receive(left, 1, threading.Event())
        right.sendall(b"ab")
        assert fake_adb_server._receive(left, 1, threading.Event()) == b"a"
        assert left.gettimeout() == 0.2
        stopped = threading.Event()
        stopped.set()
        assert fake_adb_server._receive(left, 1, stopped) == b""


def leave_open(left: contextlib.ExitStack, error: Exception | None) -> None:
    """A test that leaves a stream open and then raises `error`, if any."""
    with FakeAdbServer() as server:
        server.add_device("d1")
        server.on_stream("d1", "cat", echo)
        left.callback(client_for(server).open_exec("d1", "cat").close)
        if error is not None:
            raise error


def test_an_open_stream_is_a_note_on_the_error_of_the_test() -> None:
    error = ZeroDivisionError()
    with contextlib.ExitStack() as left:
        with pytest.raises(ZeroDivisionError) as caught:
            leave_open(left, error)
        assert caught.value is error
        assert "exec:cat on d1" in error.__notes__[0]


def test_an_open_stream_fails_a_test_that_has_no_error() -> None:
    with (
        contextlib.ExitStack() as left,
        pytest.raises(AssertionError, match="exec:cat on d1"),
    ):
        leave_open(left, None)
