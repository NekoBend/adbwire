"""Reading the failure of an `input` or `am` command from its output."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Final

from adbwire.errors import InputFailedError

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping


# Input commands. The device-side exit status is read through a marker, because
# the adb ``shell:`` service does not return it. Measured on API 24-36: the
# status is 0 even for a nonexistent ``input`` subcommand, so 0 does not prove
# success by itself; failure also prints usage text or an exception.
EXIT_MARKER: Final = "uiprobe-exit:"


_EXIT_SUFFIX: Final = f"; echo {EXIT_MARKER}$?"


_OUTPUT_LIMIT: Final = 200


_EXIT_VALUE: Final = re.compile(r"0|[1-9][0-9]{0,9}")


# The largest exit status a shell reports.
_MAX_STATUS: Final = 255


def _escaped(text: str, limit: int = 200) -> str:
    """Return `text` cut to `limit` characters and escaped to printable ASCII."""
    return ascii(text[:limit])[1:-1]


def _shown(text: str, limit: int = 1000) -> str:
    """Return the first `limit` characters of `text` for the message of an error.

    Characters that can be printed stay as they are. Every other one (controls,
    line breaks, characters that change the direction of the text) is escaped,
    since a message is often printed to a terminal.
    """
    return "".join(
        char if char.isprintable() else ascii(char)[1:-1] for char in text[:limit]
    )


def _lines(text: str) -> list[str]:
    """Split shell output at line feeds only, dropping one CR at each line end."""
    return [line.removesuffix("\r") for line in text.split("\n")]


def _each_line(text: str, end: int | None = None) -> Iterator[str]:
    """The lines of `text` up to `end` as `_lines` gives them, one at a time: a
    list of all of them can take many times the memory of the text."""
    start, end = 0, len(text) if end is None else end
    while (feed := text.find("\n", start, end)) >= 0:
        yield text[start:feed].removesuffix("\r")
        start = feed + 1
    yield text[start:end].removesuffix("\r")


def _last_line(text: str) -> tuple[int, str]:
    """Where the last line of `text` that is not empty starts, and the line;
    0 and "" when all are empty."""
    end = len(text)
    while True:
        start = text.rfind("\n", 0, end) + 1
        line = text[start:end].removesuffix("\r")
        if line or start == 0:
            return start, line
        end = start - 1


def _start_of_output(lines: Iterator[str]) -> str:
    """The lines that are not empty, joined, without the space around them, cut
    to `_OUTPUT_LIMIT` characters."""
    output = ""
    for line in lines:
        if not line:
            continue
        output = f"{output}\n{line}" if output else line.lstrip()
        if len(output) >= _OUTPUT_LIMIT:
            break
    return output[:_OUTPUT_LIMIT].rstrip()


def _escaped_line(text: str) -> str:
    """Return the first line of `text` that is not blank, cut and escaped.

    Spaces and tabs around it are removed; a line made only of them is blank.
    """
    lines = (line.strip(" \t") for line in _each_line(text))
    return _escaped(next((line for line in lines if line), ""))


def _input_failure(
    command: str, where: Mapping[str, object], text: str
) -> InputFailedError | None:
    """Judge the output of an input command; None means the device reported 0.

    `where` names what was sent (``point``, or ``from``, ``to`` and
    ``duration_ms``, or ``key``) and goes into the details after ``command``.
    Empty lines are ignored; a status over 255, or a marker line cut before its
    line feed, is ``no_exit_status``.
    """
    # Text after the last line feed is a cut reply: its marker is not read.
    cut = text[text.rfind("\n") + 1 :].removesuffix("\r") != ""
    start, last = _last_line(text)
    details: dict[str, object] = {"command": command, **where}
    value = last.removeprefix(EXIT_MARKER) if last.startswith(EXIT_MARKER) else None
    # Where the output ends: before the marker line, when that is taken for one.
    end = max(start - 1, 0)
    if (
        value is None
        or cut
        or not _EXIT_VALUE.fullmatch(value)
        or int(value) > _MAX_STATUS
    ):
        reason = "no_exit_status"
        end = len(text)
    elif int(value) != 0:
        reason = "exit_status"
        details["exit_status"] = int(value)
    elif any(_each_line(text, end)):
        reason = "unexpected_output"
    else:
        return None
    details["reason"] = reason
    output = _start_of_output(_each_line(text, end))
    if output:
        details["output"] = output
    messages = {
        "no_exit_status": "the device did not report an exit status for the input",
        "exit_status": f"input failed on the device with exit status {value}",
        "unexpected_output": "input printed a line other than the exit status marker",
    }
    return InputFailedError(messages[reason], details=details)
