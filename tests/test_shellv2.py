"""The shell protocol v2 in `adbwire.shellv2`: packets in any split, the exit
status, and errors that do not lose the output before them."""

from __future__ import annotations

import random
import struct
from collections import deque

import pytest

from adbwire.errors import AdbError
from adbwire.shellv2 import (
    CLOSE_STDIN,
    MAX_SHELL_PACKET,
    SHELL_V2,
    ShellV2Decoder,
    collect_events,
    collect_parts,
    shell_request,
)

OUT, ERR, EXIT = 1, 2, 3


def packet(kind: int, payload: bytes) -> bytes:
    return bytes([kind]) + len(payload).to_bytes(4, "little") + payload


WHOLE = (
    packet(OUT, b"first\n")
    + packet(ERR, b"oops")
    + packet(OUT, b"")
    + packet(9, b"unknown")
    + packet(OUT, b"last")
    + packet(EXIT, b"\x07")
)
EVENTS = [("stdout", b"first\n"), ("stderr", b"oops"), ("stdout", b"last")]


def joined(events) -> list[tuple[str, bytes]]:
    """The events, with neighbours of one kind as one."""
    found: list[tuple[str, bytes]] = []
    for kind, payload in events:
        if found and found[-1][0] == kind:
            found[-1] = (kind, found[-1][1] + payload)
        else:
            found.append((kind, payload))
    return found


def reads(data: bytes, sizes) -> list[bytes]:
    found, pos = [], 0
    while pos < len(data):
        size = next(sizes)
        found.append(data[pos : pos + size])
        pos += size
    return found


def check_split(pieces: list[bytes]) -> None:
    """Both collectors give EVENTS and the status 7 for `pieces`."""
    decoder, partial, events = ShellV2Decoder(), bytearray(), []
    results = [collect_events(decoder, piece, partial, events) for piece in pieces]
    assert events == EVENTS
    assert not partial
    assert results == [(None, None)] * (len(pieces) - 1) + [(7, None)]
    decoder, parts = ShellV2Decoder(), deque()
    results = [collect_parts(decoder, piece, parts) for piece in pieces]
    assert joined(parts) == EVENTS
    assert results == [(None, None)] * (len(pieces) - 1) + [(7, None)]


def test_all_in_one_read() -> None:
    check_split([WHOLE])


@pytest.mark.parametrize("cut", range(1, len(WHOLE)))
def test_cut_at_every_place(cut: int) -> None:
    check_split([WHOLE[:cut], WHOLE[cut:]])


@pytest.mark.parametrize("size", [1, 2, 3, 4, 5, 6, 7])
def test_reads_of_one_size(size: int) -> None:
    check_split(reads(WHOLE, iter(lambda: size, None)))


def test_reads_of_random_sizes() -> None:
    chance = random.Random(1)  # noqa: S311 - not for security
    for _ in range(300):
        check_split(reads(WHOLE, iter(lambda: chance.randrange(1, 12), None)))


def test_a_piece_is_a_view_and_says_whether_its_packet_ends() -> None:
    decoder = ShellV2Decoder()
    data = packet(OUT, b"abc") + packet(ERR, b"defg")[:7]
    pieces, status, error = decoder.feed(data)
    assert pieces == [("stdout", b"abc", True), ("stderr", b"de", False)]
    assert all(
        isinstance(view, memoryview) and view.obj is data for _, view, _ in pieces
    )
    assert (status, error) == (None, None)
    assert decoder.feed(b"fg")[0] == [("stderr", b"fg", True)]


@pytest.mark.parametrize(("kind", "name"), [(OUT, "stdout"), (ERR, "stderr")])
def test_receiving_names_the_output_that_is_arriving(kind: int, name: str) -> None:
    decoder = ShellV2Decoder()
    data = packet(kind, b"ab")
    assert decoder.receiving is None
    decoder.feed(data[:4])
    assert decoder.receiving is None
    decoder.feed(data[4:5])
    assert decoder.receiving == name
    decoder.feed(data[5:6])
    assert decoder.receiving == name
    decoder.feed(data[6:])
    assert decoder.receiving is None


@pytest.mark.parametrize("kind", [0, EXIT, 9])
def test_receiving_is_none_for_other_packets(kind: int) -> None:
    decoder = ShellV2Decoder()
    decoder.feed(packet(kind, b"ab")[:6])
    assert decoder.receiving is None


def test_a_packet_that_is_cut_short_waits_in_partial() -> None:
    decoder, partial, events = ShellV2Decoder(), bytearray(), []
    data = packet(OUT, b"whole") + packet(ERR, b"cut short")[:8]
    assert collect_events(decoder, data, partial, events) == (None, None)
    assert events == [("stdout", b"whole")]
    assert partial == b"cut"
    assert decoder.receiving == "stderr"


def test_parts_come_with_the_read_that_brings_them_and_events_at_the_end() -> None:
    data = packet(OUT, b"abcdef")
    parts, events, partial = [], [], bytearray()
    for_parts, for_events = ShellV2Decoder(), ShellV2Decoder()
    seen = []
    for piece in (data[:3], data[3:7], data[7:9], data[9:]):
        collect_parts(for_parts, piece, parts)
        collect_events(for_events, piece, partial, events)
        seen.append(([payload for _, payload in parts], len(events), bytes(partial)))
    assert seen == [
        ([], 0, b""),
        ([b"ab"], 0, b"ab"),
        ([b"ab", b"cd"], 0, b"abcd"),
        ([b"ab", b"cd", b"ef"], 1, b""),
    ]
    assert events == [("stdout", b"abcdef")]


@pytest.mark.parametrize("cut", [7, 8])  # inside the packet, and behind it
def test_output_that_was_collected_does_not_keep_the_read(cut: int) -> None:
    data = packet(OUT, b"abc")
    parts, events, partial = deque(), [], bytearray()
    for_parts, for_events = ShellV2Decoder(), ShellV2Decoder()
    for piece in (data[:cut], data[cut:]):
        collect_parts(for_parts, piece, parts)
        collect_events(for_events, piece, partial, events)
    assert {type(payload) for _, payload in (*parts, *events)} == {bytes}


@pytest.mark.parametrize(
    "data", [b"", packet(OUT, b"")[:3], packet(9, b"ab")[:6], packet(EXIT, b"ab")[:6]]
)
def test_an_end_outside_of_an_output_packet_leaves_nothing_behind(data: bytes) -> None:
    decoder, partial, events = ShellV2Decoder(), bytearray(), []
    whole = packet(OUT, b"whole")
    assert collect_events(decoder, whole + data, partial, events) == (None, None)
    assert (events, partial) == ([("stdout", b"whole")], b"")
    assert decoder.receiving is None


@pytest.mark.parametrize("status", [0, 1, 127, 255])
def test_the_exit_status_is_one_byte(status: int) -> None:
    decoder = ShellV2Decoder()
    assert decoder.feed(packet(EXIT, bytes([status]))) == ([], status, None)


@pytest.mark.parametrize("first", [0, 5])
def test_a_longer_exit_packet_gives_its_first_byte_once_it_is_whole(first: int) -> None:
    decoder = ShellV2Decoder()
    data = packet(EXIT, bytes([first, 6, 7]))
    assert decoder.feed(data[:6]) == ([], None, None)
    assert decoder.feed(data[6:7]) == ([], None, None)
    assert decoder.feed(data[7:]) == ([], first, None)


def check_after_exit(error: AdbError | None) -> None:
    assert type(error) is AdbError
    assert error.details == {"reason": "data_after_exit"}


def test_data_behind_the_exit_packet_leaves_the_status_valid() -> None:
    decoder, events = ShellV2Decoder(), []
    data = packet(OUT, b"x") + packet(EXIT, b"\x03") + packet(OUT, b"late")
    status, error = collect_parts(decoder, data, events)
    assert status == 3
    assert events == [("stdout", b"x")]
    check_after_exit(error)


def test_every_read_after_the_exit_is_an_error_but_an_empty_one() -> None:
    decoder = ShellV2Decoder()
    decoder.feed(packet(EXIT, b"\x03"))
    assert decoder.feed(b"") == ([], None, None)
    for _ in range(2):
        pieces, status, error = decoder.feed(packet(OUT, b"late"))
        assert (pieces, status) == ([], None)
        check_after_exit(error)


@pytest.mark.parametrize("cut", range(1, 5))
@pytest.mark.parametrize(
    ("header", "details"),
    [
        (struct.pack("<BI", EXIT, 0), {"reason": "empty_exit_packet"}),
        *(
            (
                struct.pack("<BI", kind, length),
                {"reason": "packet_too_long", "length": length},
            )
            for kind in (OUT, ERR, EXIT, 9)
            for length in (MAX_SHELL_PACKET + 1, 0xFFFFFFFF)
        ),
    ],
)
def test_a_bad_length_ends_the_decoding_and_keeps_the_output_before_it(
    header: bytes, details: dict[str, object], cut: int
) -> None:
    before = packet(OUT, b"before")
    # In one read, and with the header in two.
    for pieces in (
        [before + header + b"rest"],
        [before + header[:cut], header[cut:] + b"rest"],
    ):
        decoder, partial, events = ShellV2Decoder(), bytearray(), []
        for piece in pieces[:-1]:
            assert collect_events(decoder, piece, partial, events) == (None, None)
        status, error = collect_events(decoder, pieces[-1], partial, events)
        assert status is None
        assert type(error) is AdbError
        assert error.details == details
        assert events == [("stdout", b"before")]
        assert decoder.receiving is None
        check_after_exit(decoder.feed(b"more")[2])
    parts = []
    _, error = collect_parts(ShellV2Decoder(), before + header + b"rest", parts)
    assert parts == [("stdout", b"before")]
    assert error is not None
    assert error.details == details


def test_the_longest_packet_is_accepted() -> None:
    decoder = ShellV2Decoder()
    header = struct.pack("<BI", OUT, MAX_SHELL_PACKET)
    assert decoder.feed(header) == ([], None, None)
    assert decoder.receiving == "stdout"
    chunk = bytes(range(256)) * 4096
    for left in reversed(range(16)):
        assert decoder.feed(chunk) == ([("stdout", chunk, left == 0)], None, None)


def test_the_request_and_the_constants() -> None:
    assert shell_request("echo 'a b'") == "shell,v2,raw:echo 'a b'"
    assert SHELL_V2 == "shell_v2"
    assert CLOSE_STDIN == b"\x04\x00\x00\x00\x00"
    assert MAX_SHELL_PACKET == 16 * 1024 * 1024


@pytest.mark.parametrize("command", [b"ls", None, ["ls"]])
def test_a_command_that_is_no_string_is_refused(command) -> None:
    with pytest.raises(TypeError, match="command must be a string"):
        shell_request(command)
