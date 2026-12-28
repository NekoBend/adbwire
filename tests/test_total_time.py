"""The time that a short answer can take in all, on a clock of its own.

A timeout is the silence allowed, so an answer in small pieces could take any
time. The version, the device list, a property and the identity of a device
have the client's timeout for the whole answer; the output of a command does not.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

import pytest

from adbwire import adb
from adbwire.adb import DEFAULT_SERVER, MAX_SHORT_OUTPUT_BYTES, AdbClient
from adbwire.errors import AdbError
from adbwire.select import _getprop

if TYPE_CHECKING:
    from collections.abc import Callable

SERIAL = "emulator-5554"
START = 100.0  # the clock does not start at 0: a duration must not pass for a time
GAP = 0.5  # seconds between two pieces
TIMEOUT = 2.0  # of the client


class _Trickle:
    """A connection, and the clock: one byte of the answer every `GAP` seconds."""

    until: float | None = None

    def __init__(self, answer: bytes) -> None:
        self.answer = answer
        self.now = START
        self.arrives = START + GAP
        self.timeout = TIMEOUT
        self.sent = b""

    def __enter__(self) -> _Trickle:
        return self

    def __exit__(self, *_exc: object) -> None:
        return None

    def perf_counter(self) -> float:
        return self.now

    def monotonic(self) -> float:
        return self.now

    def gettimeout(self) -> float:
        return self.timeout

    def settimeout(self, timeout: float) -> None:
        self.timeout = timeout

    def sendall(self, data: bytes) -> None:
        self.sent += data

    def recv(self, _size: int) -> bytes:
        if self.arrives > self.now + self.timeout:
            self.now += self.timeout
            raise TimeoutError
        self.now = max(self.now, self.arrives)
        self.arrives = self.now + GAP
        piece, self.answer = self.answer[:1], self.answer[1:]
        return piece


def client_with(
    monkeypatch: pytest.MonkeyPatch, answer: bytes
) -> tuple[AdbClient, _Trickle]:
    sock = _Trickle(answer)
    client = AdbClient(DEFAULT_SERVER, start_server=False, timeout=TIMEOUT)
    monkeypatch.setattr(adb, "time", sock)
    monkeypatch.setattr(client, "_connect", lambda **_kwargs: sock)
    return client, sock


def short_shell(client: AdbClient) -> bytes:
    return client.shell(SERIAL, "x", _max_output=MAX_SHORT_OUTPUT_BYTES)


@pytest.mark.parametrize(
    ("ask", "answer"),
    [
        (AdbClient.server_version, b"OKAY00040029"),
        (AdbClient.devices, b"OKAY0003abc"),
        (AdbClient.server_version, b"FAIL0003abc"),
        (short_shell, b"OKAYOKAY1\n"),
    ],
    ids=["version", "devices", "refusal", "property"],
)
def test_a_short_answer_ends_after_the_timeout_in_all(
    monkeypatch: pytest.MonkeyPatch, ask: Callable[[AdbClient], object], answer: bytes
) -> None:
    client, sock = client_with(monkeypatch, answer)
    with pytest.raises(AdbError) as caught:
        ask(client)
    assert caught.value.details["reason"] == "timeout"
    assert caught.value.details["timeout_seconds"] == TIMEOUT
    assert sock.now - START == pytest.approx(TIMEOUT)


def test_a_property_that_comes_too_slowly_counts_as_unreadable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, sock = client_with(monkeypatch, b"OKAYOKAY35\n")
    assert _getprop(client, SERIAL, "ro.build.version.sdk") is None
    assert sock.now - START == pytest.approx(TIMEOUT)


def test_the_output_of_a_command_may_take_longer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for ask in (AdbClient.shell, AdbClient.exec_out):
        client, sock = client_with(monkeypatch, b"OKAYOKAYlong output\n")
        assert ask(client, SERIAL, "x") == b"long output\n"
        assert sock.now - START > 4 * TIMEOUT


def test_the_silence_still_ends_a_read_first(monkeypatch: pytest.MonkeyPatch) -> None:
    sock = _Trickle(b"")
    sock.timeout, sock.arrives, sock.until = 1.0, START + 50, START + 10
    monkeypatch.setattr(adb, "time", sock)
    with pytest.raises(TimeoutError):
        adb._recv(cast("adb.socket.socket", sock), 1)
    assert sock.now - START == pytest.approx(1.0)
    assert sock.timeout == 1.0
