"""``AdbClient.push`` (the ``sync:`` service) and ``AdbClient.open_exec``."""

from __future__ import annotations

import ctypes
import io
import threading
import tracemalloc
from typing import TYPE_CHECKING

import pytest

from adbwire import adb
from adbwire.adb import SYNC_CHUNK, AdbClient, ServerAddress
from adbwire.errors import AdbError, DeviceNotFoundError

if TYPE_CHECKING:
    from collections.abc import Callable

    from .fake_adb_server import FakeAdbServer, Stream

SERIAL = "emulator-5554"
PATH = "/data/local/tmp/uiprobe-clip.jar"


@pytest.fixture
def server(fake_adb: FakeAdbServer) -> FakeAdbServer:
    fake_adb.add_device(SERIAL, transport_id=7)
    fake_adb.allow_sync(SERIAL)
    return fake_adb


def client_for(server: FakeAdbServer, timeout: float = 2) -> AdbClient:
    host, port = server.address.removeprefix("tcp:").rsplit(":", 1)
    return AdbClient(ServerAddress(host, int(port)), timeout=timeout)


# --- push ---


def test_push_sends_one_file_with_its_mode_and_time(server):
    client_for(server).push(SERIAL, PATH, b"abc", mtime=1234)
    assert server.requests == [f"host:transport:{SERIAL}", "sync:"]
    (push,) = server.pushes
    assert (push.serial, push.path, push.mode, push.data) == (
        SERIAL,
        PATH,
        0o100600,
        b"abc",
    )
    assert (push.mtime, push.chunks) == (1234, (3,))


def test_push_splits_data_into_chunks_of_at_most_the_sync_limit(server):
    data = bytes(range(256)) * (SYNC_CHUNK * 2 // 256 + 3)
    client_for(server).push(SERIAL, PATH, data)
    (push,) = server.pushes
    assert push.data == data
    assert push.chunks == (SYNC_CHUNK, SYNC_CHUNK, len(data) - 2 * SYNC_CHUNK)


def test_push_of_no_bytes_sends_an_empty_file(server):
    client_for(server).push(SERIAL, PATH, b"")
    assert [(p.data, p.chunks) for p in server.pushes] == [(b"", ())]


def test_push_by_transport_id(server):
    client_for(server).push(SERIAL, PATH, b"x", transport_id=7)
    assert server.requests[0] == "host:transport-id:7"


def test_push_keeps_the_mode_given(server):
    client_for(server).push(SERIAL, PATH, b"x", mode=0o100644)
    assert server.pushes[0].mode == 0o100644


def test_a_refused_file_is_an_adb_error_with_the_devices_message(server):
    server.fail_pushes("couldn't create file: Read-only file system")
    with pytest.raises(AdbError) as caught:
        client_for(server).push(SERIAL, PATH, b"x")
    assert caught.value.details["message"] == (
        "couldn't create file: Read-only file system"
    )
    assert caught.value.details["request"] == "sync:"


@pytest.mark.parametrize(("length", "kept"), [(4096, True), (4097, False)])
def test_the_message_of_a_refused_file_is_kept_up_to_4096_bytes(server, length, kept):
    server.fail_pushes("x" * length)
    with pytest.raises(AdbError) as caught:
        client_for(server).push(SERIAL, PATH, b"x")
    assert caught.value.details.get("message") == ("x" * length if kept else None)


@pytest.mark.parametrize(
    "path",
    [
        "",
        "relative/x.jar",
        "/a,b",
        "/a\nb",
        "/a\0b",
        "/" + "x" * 1000,
        "/" + "\u3042" * 400,
    ],
)
def test_a_bad_path_is_refused_before_any_connection(server, path):
    with pytest.raises(ValueError, match="not a device file path"):
        client_for(server).push(SERIAL, path, b"x")
    assert server.requests == []


def test_push_to_a_missing_device_is_a_device_error(server):
    with pytest.raises(DeviceNotFoundError):
        client_for(server).push("other", PATH, b"x")
    assert server.pushes == []


def test_the_before_send_check_runs_after_the_transport_and_can_stop_it(server):
    seen = []

    def check() -> None:
        seen.append(list(server.requests))
        msg = "stop"
        raise RuntimeError(msg)

    with pytest.raises(RuntimeError, match="stop"):
        client_for(server).push(SERIAL, PATH, b"x", _before_send=check)
    assert seen == [[f"host:transport:{SERIAL}"]]
    assert server.pushes == []


def test_sync_is_refused_in_strict_mode_unless_allowed(fake_adb):
    fake_adb.add_device(SERIAL)
    fake_adb.allow_only(["true"])
    with pytest.raises(AdbError, match="not allowed"):
        client_for(fake_adb).push(SERIAL, PATH, b"x")
    assert fake_adb.unexpected == [f"sync: (for {SERIAL})"]
    fake_adb.unexpected.clear()


# --- open_exec ---


def talker(log: list[object]) -> Callable[[Stream], None]:
    """A command that reads one line, answers ok, waits for a byte, then clears."""

    def handler(stream: Stream) -> None:
        log.append(("line", stream.read_line()))
        stream.send(b"ok\n")
        log.append(("byte", stream.wait_byte(2)))
        stream.send(b"cleared\r\n")

    return handler


def test_exec_stream_exchanges_input_and_output_while_the_command_runs(server):
    log: list[object] = []
    server.on_stream(SERIAL, "cat", talker(log))
    with client_for(server).open_exec(SERIAL, "cat") as stream:
        stream.send("日本語\n".encode())
        assert stream.read_line() == b"ok"
        assert log == [("line", "日本語".encode())]  # input arrived whole
        stream.send(b"x")
        assert stream.read_line() == b"cleared"  # the CR is dropped
        assert stream.read_line() is None  # the output ended
    assert log[1] == ("byte", True)
    assert server.requests == [f"host:transport:{SERIAL}", "exec:cat"]


def test_exec_stream_sees_the_end_of_input_when_it_is_closed(server):
    seen: list[object] = []

    def handler(stream: Stream) -> None:
        seen.append(stream.read_line())
        seen.append(stream.read_line())

    server.on_stream(SERIAL, "cat", handler)
    with client_for(server).open_exec(SERIAL, "cat") as stream:
        stream.send(b"one\n")
    deadline = threading.Event()
    for _ in range(100):
        if len(seen) == 2:
            break
        deadline.wait(0.02)
    assert seen == [b"one", None]


def test_a_silent_command_times_out_with_the_output_stage(server):
    release = threading.Event()
    server.on_stream(SERIAL, "cat", lambda _stream: release.wait(5))
    try:
        with (
            client_for(server).open_exec(SERIAL, "cat") as stream,
            pytest.raises(AdbError) as caught,
        ):
            stream.read_line(timeout=0.2)
        assert caught.value.details["reason"] == "timeout"
        assert caught.value.details["stage"] == "output"
    finally:
        release.set()


def test_a_last_line_without_a_line_feed_is_returned(server):
    server.on_stream(SERIAL, "cat", lambda stream: stream.send(b"tail"))
    with client_for(server).open_exec(SERIAL, "cat") as stream:
        assert stream.read_line() == b"tail"
        assert stream.read_line() is None


def test_a_line_over_the_limit_is_an_error(server):
    server.on_stream(SERIAL, "cat", lambda stream: stream.send(b"x" * 10000))
    with (
        client_for(server).open_exec(SERIAL, "cat") as stream,
        pytest.raises(AdbError, match="line over"),
    ):
        stream.read_line()


def test_open_exec_before_send_check_stops_the_request(server):
    server.on_stream(SERIAL, "cat", lambda _stream: None)

    def check() -> None:
        msg = "stop"
        raise RuntimeError(msg)

    with pytest.raises(RuntimeError, match="stop"):
        client_for(server).open_exec(SERIAL, "cat", _before_send=check)
    assert server.requests == [f"host:transport:{SERIAL}"]


def test_an_unregistered_exec_command_is_not_a_stream(server):
    server.on_exec(SERIAL, "plain", b"hello\n")
    with client_for(server).open_exec(SERIAL, "plain") as stream:
        assert stream.read_line() == b"hello"


def test_a_sync_ok_with_a_length_is_refused(server):
    server.sync_ok_length = (5).to_bytes(4, "little")
    with pytest.raises(AdbError, match="length other than 0"):
        client_for(server).push(SERIAL, PATH, b"x")


def test_a_line_of_exactly_the_cap_is_read_and_one_byte_more_is_refused(server):
    from adbwire.adb import MAX_STREAM_LINE

    server.on_stream(
        SERIAL, "cat", lambda stream: stream.send(b"x" * MAX_STREAM_LINE + b"\nrest\n")
    )
    with client_for(server).open_exec(SERIAL, "cat") as stream:
        assert stream.read_line() == b"x" * MAX_STREAM_LINE
        assert stream.read_line() == b"rest"
    server.on_stream(
        SERIAL, "dog", lambda stream: stream.send(b"x" * (MAX_STREAM_LINE + 1) + b"\n")
    )
    with (
        client_for(server).open_exec(SERIAL, "dog") as stream,
        pytest.raises(AdbError, match="line over"),
    ):
        stream.read_line()


def test_a_long_line_that_arrives_whole_with_its_line_feed_is_refused(server):
    server.on_stream(SERIAL, "cat", lambda stream: stream.send(b"x" * 5000 + b"\n"))
    with (
        client_for(server).open_exec(SERIAL, "cat") as stream,
        pytest.raises(AdbError, match="line over"),
    ):
        stream.read_line()


@pytest.mark.parametrize("kind", [bytearray, memoryview])
def test_push_takes_bytes_of_another_kind(server, kind):
    client_for(server).push(SERIAL, PATH, kind(b"abc"))
    assert [(p.data, p.chunks) for p in server.pushes] == [(b"abc", (3,))]


def test_push_counts_the_bytes_of_a_view_with_wider_items(server):
    data = bytes(range(8))
    client_for(server).push(SERIAL, PATH, memoryview(data).cast("I"))
    assert [(p.data, p.chunks) for p in server.pushes] == [(data, (8,))]


class _BytesClaimingAView(bytes):
    __class__ = memoryview  # type: ignore[assignment]


def test_push_sends_bytes_that_claim_to_be_a_view_as_they_are(server):
    client_for(server).push(SERIAL, PATH, _BytesClaimingAView(b"abc"))
    assert [(p.data, p.chunks) for p in server.pushes] == [(b"abc", (3,))]


@pytest.mark.parametrize(
    "view",
    [
        memoryview(bytes(range(16)))[::2],
        memoryview(bytes(range(16)))[::-1],
        memoryview(ctypes.c_uint32(1)),
        memoryview(bytes(range(16))).cast("I")[::2],
        memoryview(bytes(range(16))).cast("B", (4, 4)),
        memoryview((ctypes.c_uint32 * 2)(1, 2)),
        memoryview(b""),
        memoryview(b"").cast("I"),
        memoryview(bytearray(b"abc")).toreadonly(),
    ],
    ids=[
        "gaps",
        "backwards",
        "one_value",
        "wide_gaps",
        "table",
        "ctypes",
        "empty",
        "empty_wide",
        "read_only",
    ],
)
def test_push_sends_the_bytes_of_every_view(server, view):
    client_for(server).push(SERIAL, PATH, view)
    (push,) = server.pushes
    assert push.data == view.tobytes()
    assert sum(push.chunks) == len(view.tobytes())


def test_push_splits_a_wide_view_at_the_sync_limit(server):
    data = bytes(range(256)) * (SYNC_CHUNK // 256 + 1)
    client_for(server).push(SERIAL, PATH, memoryview(data).cast("I"))
    (push,) = server.pushes
    assert push.data == data
    assert push.chunks == (SYNC_CHUNK, 256)


def test_a_view_is_not_copied_before_it_is_split():
    data = bytes(1000)
    shown = adb._as_bytes(memoryview(data).cast("I"))
    assert isinstance(shown, memoryview)
    assert shown.obj is data


@pytest.mark.parametrize("size", [0, 3, SYNC_CHUNK + 1])
def test_a_refused_push_keeps_no_hold_of_the_data(server, size):
    server.fail_pushes("Read-only file system")
    client = client_for(server)
    source = io.BytesIO(b"x" * size)
    # The traceback is kept in `caught` while the buffer is closed.
    with (
        pytest.raises(AdbError) as caught,
        source,
        source.getbuffer() as view,
    ):
        client.push(SERIAL, PATH, view)
    assert caught.value.details["message"] == "Read-only file system"
    data = bytearray(b"x" * size)
    with pytest.raises(AdbError):
        client.push(SERIAL, PATH, data)
    data.append(1)  # BufferError while something holds a view of it


@pytest.mark.parametrize(
    ("path", "more"),
    [
        (PATH, {}),
        (PATH, {"mtime": "1"}),
        (PATH, {"mode": "1"}),
        ("relative", {}),
        (None, {}),
    ],
    ids=["by_the_device", "mtime", "mode", "path", "path_type"],
)
def test_a_refused_push_keeps_no_hold_of_a_view_made_for_it(server, path, more):
    server.fail_pushes("Read-only file system")
    client = client_for(server)
    source = io.BytesIO(b"header" + b"x" * SYNC_CHUNK)
    caught: list[Exception] = []
    with source:
        with source.getbuffer() as view:
            try:
                client.push(SERIAL, path, view[6:], **more)
            except (AdbError, TypeError, ValueError) as error:
                caught.append(error)  # with its traceback
        source.write(b"longer than before" * SYNC_CHUNK)  # resizes the buffer
    assert len(caught) == 1


class _Stop(Exception):  # noqa: N818
    """Ends the building of what is sent, as a lack of memory could."""


class _StopsAtTheEnd(list):
    """Takes one piece of data, then fails."""

    def append(self, frame) -> None:
        if len(self) == 2:
            raise _Stop
        super().append(frame)


def test_building_that_fails_keeps_no_hold_of_the_data() -> None:
    source = io.BytesIO(b"x" * (2 * SYNC_CHUNK))
    kept: list[Exception] = []
    with source, source.getbuffer() as view:
        frames = _StopsAtTheEnd([b"SEND"])
        try:
            adb._add_data(frames, view[6:])
        except _Stop as error:
            kept.append(error)
    assert source.closed  # BufferError while something holds a view of it
    assert len(kept) == 1


@pytest.mark.parametrize("more", [{"transport_id": "7"}, {"mtime": "1"}, {}])
def test_the_error_of_a_push_keeps_no_copy_of_the_file(server, more):
    if tracemalloc.is_tracing():
        pytest.skip("memory is traced already (-X tracemalloc)")
    server.fail_pushes("Read-only file system")
    client = client_for(server)
    data = b"x" * (32 * SYNC_CHUNK)
    kept: list[Exception] = []
    tracemalloc.start()
    try:
        try:
            client.push(SERIAL, PATH, data, **more)
        except (AdbError, TypeError) as error:
            kept.append(error)  # with its traceback
        held = tracemalloc.get_traced_memory()[0]
    finally:
        tracemalloc.stop()
    assert len(kept) == 1
    # The fake server, in this process, keeps what it was sent.
    received = sum(len(push.data) for push in server.pushes)
    assert held < received + len(data) // 2


class _Part(bytes):
    """Three bytes of a longer store, as a bytes subclass may show itself."""

    def __len__(self) -> int:
        return 3

    def __getitem__(self, key):
        return bytes(self)[:3][key]

    def __bytes__(self) -> bytes:
        return b"abc"


def test_a_bytes_subclass_is_sent_as_it_shows_itself(server):
    client_for(server).push(SERIAL, PATH, _Part(b"abc-and-more"))
    assert [(p.data, p.chunks) for p in server.pushes] == [(b"abc", (3,))]


def test_the_view_of_the_caller_stays_usable(server):
    view = memoryview(b"abc")
    client_for(server).push(SERIAL, PATH, view)
    assert view.tobytes() == b"abc"
