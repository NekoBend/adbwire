"""The shell protocol v2, without a connection.

It is how a command on a device sends its output, its errors and its exit
status apart from each other. For code that talks to the adb server in its own
way; nothing here opens a socket or waits. `AdbClient` does not use it.

The device needs the feature `SHELL_V2` (see `adbwire.wire.parse_features`).
After the ``OKAY`` to `shell_request` both sides send packets: one byte for the
kind, four bytes for the length (little-endian), then that many bytes.
"""

from __future__ import annotations

import struct

# Imported at run time, not only for type checking, so that
# typing.get_type_hints() resolves the annotations of the public API.
from collections.abc import MutableSequence  # noqa: TC003
from typing import Final, Literal

from adbwire.errors import AdbError
from adbwire.wire import _plain_text

__all__ = [
    "CLOSE_STDIN",
    "MAX_SHELL_PACKET",
    "SHELL_V2",
    "ShellEvent",
    "ShellPiece",
    "ShellV2Decoder",
    "collect_events",
    "collect_parts",
    "shell_request",
]

type _Output = Literal["stdout", "stderr"]
# What `collect_events` and `collect_parts` give: which output, and its bytes.
type ShellEvent = tuple[_Output, bytes]
# What `ShellV2Decoder.feed` gives: which output, a view of its bytes, and
# whether they end their packet.
type ShellPiece = tuple[_Output, memoryview, bool]

# The feature of a device that understands `shell_request`.
SHELL_V2: Final = "shell_v2"
# The longest packet that is accepted, in bytes. The largest seen from a device
# were 64 to 80 KiB; the limit bounds what one packet can make a reader hold.
MAX_SHELL_PACKET: Final = 16 * 1024 * 1024

_HEADER = struct.Struct("<BI")
_STDOUT: Final = 1
_STDERR: Final = 2
_EXIT: Final = 3
_CLOSE_STDIN: Final = 4
# The packet that closes the command's standard input. Sent first, it keeps a
# command that reads its input from waiting for it.
CLOSE_STDIN: Final = _HEADER.pack(_CLOSE_STDIN, 0)


def shell_request(command: str) -> str:
    """Return the request that runs `command` with the shell protocol v2, on a
    connection where the device is selected.

    The shell of the device reads `command`; `adbwire.adb.quote_args` joins
    arguments into one.

    Raises:
        TypeError: `command` is not a string. Nothing else is checked.
    """
    return f"shell,v2,raw:{_plain_text(command, 'command')}"


def _after_exit() -> AdbError:
    return AdbError(
        "the device sent data after the exit packet",
        details={"reason": "data_after_exit"},
    )


def _bad_length(length: int) -> AdbError:
    """The error of a packet that is too long, or of an exit packet of 0 bytes."""
    if length == 0:
        return AdbError(
            "the device sent an empty exit packet",
            details={"reason": "empty_exit_packet"},
        )
    return AdbError(
        f"the device sent a packet longer than {MAX_SHELL_PACKET} bytes",
        details={"reason": "packet_too_long", "length": length},
    )


class ShellV2Decoder:
    """Reads what a command sends, in whatever pieces it arrives.

    Use one decoder for each command and give every read to `feed`. It keeps no
    output: between two calls it holds a part of a header (at most 4 bytes),
    the kind and the rest of the packet that is arriving, and the exit status.
    """

    __slots__ = ("_done", "_header", "_kind", "_remaining", "_status")

    def __init__(self) -> None:
        self._header = bytearray()
        self._kind = 0
        self._remaining = 0
        self._status: int | None = None
        self._done = False

    def feed(self, data: bytes) -> tuple[list[ShellPiece], int | None, AdbError | None]:
        """Decode `data`, the bytes of one read.

        Returns three values:

        - The output in order, as ``(kind, payload, ends)``. `kind` is
          ``"stdout"`` or ``"stderr"``. `payload` is the part of one packet
          that lies in `data`: a view of it, not a copy, so keeping it keeps
          all of `data`. `ends` says whether it is the last part of its packet.
          Empty packets and packets of another kind are left out.
        - The exit status when `data` completed it, else None.
        - The error that ended the decoding, or None. It is returned and not
          raised, so the output before it is not lost. ``details["reason"]`` is
          ``"empty_exit_packet"``, ``"packet_too_long"`` (more than
          `MAX_SHELL_PACKET` bytes; ``details["length"]`` has the number) or
          ``"data_after_exit"``. The last one can come together with an exit
          status, which is valid.

        After the exit status or an error, all further data gives the error
        ``"data_after_exit"``.
        """
        pieces: list[ShellPiece] = []
        size = len(data)
        if self._done and size:
            return pieces, None, _after_exit()
        view = memoryview(data)
        pos = 0
        while pos < size:
            if self._remaining == 0:
                if size - pos >= _HEADER.size and not self._header:
                    self._kind, self._remaining = _HEADER.unpack_from(data, pos)
                    pos += _HEADER.size
                else:
                    take = min(_HEADER.size - len(self._header), size - pos)
                    self._header += view[pos : pos + take]
                    pos += take
                    if len(self._header) < _HEADER.size:
                        break
                    self._kind, self._remaining = _HEADER.unpack(self._header)
                    self._header.clear()
                if self._remaining > MAX_SHELL_PACKET or (
                    self._kind == _EXIT and self._remaining == 0
                ):
                    self._done = True
                    length, self._remaining = self._remaining, 0
                    return pieces, None, _bad_length(length)
                continue
            end = min(pos + self._remaining, size)
            self._remaining -= end - pos
            ends = self._remaining == 0
            if self._kind == _STDOUT:
                pieces.append(("stdout", view[pos:end], ends))
            elif self._kind == _STDERR:
                pieces.append(("stderr", view[pos:end], ends))
            elif self._kind == _EXIT:
                if self._status is None:
                    self._status = data[pos]
                if ends:
                    self._done = True
                    return pieces, self._status, _after_exit() if end < size else None
            pos = end
        return pieces, None, None

    @property
    def receiving(self) -> Literal["stdout", "stderr"] | None:
        """``"stdout"`` or ``"stderr"`` while only a part of such a packet has
        arrived, else None."""
        if self._remaining == 0:
            return None
        if self._kind == _STDOUT:
            return "stdout"
        return "stderr" if self._kind == _STDERR else None


def collect_events(
    decoder: ShellV2Decoder,
    data: bytes,
    partial: bytearray,
    pending: MutableSequence[ShellEvent],
) -> tuple[int | None, AdbError | None]:
    """Decode one read, and add each output packet that is complete to
    `pending` as ``(kind, payload)``. Empty ones are left out.

    Output whose packet has not arrived whole waits in `partial`, up to
    `MAX_SHELL_PACKET` bytes: start with an empty one and pass the same at
    every call. When the connection ends between the header of such a packet
    and its end, `partial` has the output that arrived of it and
    ``decoder.receiving`` is its kind. When it ends anywhere else, `partial` is
    empty and ``decoder.receiving`` is None.

    Returns:
        The exit status and the error, as `ShellV2Decoder.feed`.
    """
    pieces, status, error = decoder.feed(data)
    for kind, piece, ends in pieces:
        partial += piece
        if ends:
            pending.append((kind, bytes(partial)))
            partial.clear()
    return status, error


def collect_parts(
    decoder: ShellV2Decoder, data: bytes, pending: MutableSequence[ShellEvent]
) -> tuple[int | None, AdbError | None]:
    """Decode one read, and add the output in it to `pending` at once, as
    ``(kind, payload)``, also when its packet is not complete.

    Use this or `collect_events` for one decoder, not both.

    Returns:
        The exit status and the error, as `ShellV2Decoder.feed`.
    """
    pieces, status, error = decoder.feed(data)
    pending.extend((kind, bytes(piece)) for kind, piece, _ in pieces)
    return status, error
