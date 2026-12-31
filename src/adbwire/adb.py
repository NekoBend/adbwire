"""A small client for the local adb server.

This is the only module that opens a socket or starts a process. It connects
to one address (the adb server) and, when the server is not running and the
address is the default one, runs ``adb start-server`` once.
"""

from __future__ import annotations

import contextlib
import errno
import ipaddress
import os
import re
import selectors
import shlex
import socket
import subprocess
import sys
import time

# Imported at run time, not only for type checking, so that
# typing.get_type_hints() resolves the annotations of the public API.
from collections.abc import Callable, Mapping  # noqa: TC003
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Final, NamedTuple

from adbwire.errors import (
    AdbError,
    AdbServerUnavailableError,
    AdbVariableError,
    AdbwireError,
    DeviceNotFoundError,
    DeviceOfflineError,
    DeviceUnauthorizedError,
)
from adbwire.failure import _escaped, _shown

if TYPE_CHECKING:
    from collections.abc import Generator

__all__ = [
    "ADB_VARIABLE",
    "DEFAULT_SERVER",
    "AdbClient",
    "DeviceInfo",
    "ExecStream",
    "ServerAddress",
    "adb_variables",
    "find_adb",
    "parse_devices",
    "parse_devices_l",
    "quote_args",
    "resolve_server_address",
]

DEFAULT_PORT: Final = 5037
MAX_OUTPUT_BYTES: Final = 64 * 1024 * 1024
# The most output of a command whose answer is a few short lines (a property,
# the identity of a device).
MAX_SHORT_OUTPUT_BYTES: Final = 64 * 1024
START_SERVER_TIMEOUT: Final = 30.0
# How long to keep retrying the connection after `adb start-server`.
START_RETRY_SECONDS: Final = 5.0
# The longest `start_timeout`: an hour.
MAX_START_TIMEOUT: Final = 3600.0
START_RETRY_INTERVAL: Final = 0.1
# The most characters of adb's output kept when `adb start-server` fails.
START_OUTPUT_LIMIT: Final = 200
MAX_INT_DIGITS: Final = 9
# The most ASCII digits a port may have, from every source.
MAX_PORT_DIGITS: Final = 5
# The variable that names the adb executable for every tool built on adbwire.
# A tool may name one of its own, which is read first (see `find_adb`).
ADB_VARIABLE: Final = "ADBWIRE_ADB"
# The most data the sync service takes in one DATA message.
SYNC_CHUNK: Final = 64 * 1024
# The longest remote path `AdbClient.push` takes, in UTF-8 bytes: the sync
# service reads ``path,mode`` into a buffer of 1024 bytes.
MAX_REMOTE_PATH: Final = 1000
# The most an ``exec:`` stream may print in one line before it is cut off.
MAX_STREAM_LINE: Final = 4096
# details["reason"] of an `ExecStream` whose connection was reset or aborted.
STREAM_RESET: Final = "stream_reset"

_HEX4 = re.compile(rb"[0-9a-fA-F]{4}")
# A token such as ``model:Pixel`` or ``some_future_key:x`` starts the fields
# of a ``devices -l`` line. The bracketed URL in a "no permissions" state
# starts with ``[`` and so never matches.
_FIELD_TOKEN = re.compile(r"[a-z][a-z0-9_]*:")
# adb prints this in place of the serial of a device that has none.
_NO_SERIAL: Final = "(no serial number)"
_ADB_ADDRESS_VARIABLE = "ANDROID_ADB_SERVER_ADDRESS"
# Variables that choose the adb server address; a started server gets none.
_ADDRESS_VARIABLES: Final = frozenset(
    {"ADB_SERVER_SOCKET", _ADB_ADDRESS_VARIABLE, "ANDROID_ADB_SERVER_PORT"}
)


def start_blocked_by_environment() -> bool:
    """Whether a non-empty ``ANDROID_ADB_SERVER_ADDRESS`` forbids a start.

    An empty value counts as unset, like the other address variables.
    """
    return bool(os.environ.get(_ADB_ADDRESS_VARIABLE))


# A zone is a short interface name or index; checked before any lookup.
_ZONE_PATTERN: Final = re.compile(r"[0-9A-Za-z_-]+(?:\.[0-9A-Za-z_-]+)*")
_ZONE_MAX_LENGTH = 63
_ADDRESS_FORMAT = "expected tcp:HOST:PORT"
# Why the server was not started, for the message of AdbServerUnavailableError.
_START_HINTS: Final = {
    "disabled": "starting the server is disabled",
    "in_launch": (
        "a launch never starts an adb server; start it (adb start-server) and"
        " launch again"
    ),
    "address_not_default": "adb start-server is not run for an address you chose",
    # Completed with the variables that name adb (see `_adb_not_found_hint`).
    "adb_not_found": "adb was not found; install platform-tools or set ",
}
# The message of a value of ANDROID_ADB_SERVER_ADDRESS that is not accepted.
_ADDRESS_VARIABLE_MESSAGE: Final = (
    f"{_ADB_ADDRESS_VARIABLE} must be an IP address (IPv4, or IPv6 in square"
    " brackets such as [::1]) or 'localhost'; host names are not resolved, so"
    " write the server's IP address there, or set ADB_SERVER_SOCKET=tcp:IP:PORT;"
    " got {value!r}"
)


@contextlib.contextmanager
def _read_from(variable: str) -> Generator[None]:
    """Turn a `ValueError` about the value of `variable` into one that carries
    the variable's name; the message stays."""
    try:
        yield
    except ValueError as error:
        raise AdbVariableError(str(error), variable) from None


def adb_variables(tool_variable: str | None = None) -> tuple[str, ...]:
    """Return the variables that name adb, in the order `find_adb` reads them."""
    return (ADB_VARIABLE,) if tool_variable is None else (tool_variable, ADB_VARIABLE)


def _adb_not_found_hint(tool_variable: str | None) -> str:
    """The hint of a server that was not started because adb is not found."""
    return _START_HINTS["adb_not_found"] + " or ".join(
        _shown(name) for name in adb_variables(tool_variable)
    )


@dataclass(frozen=True, slots=True)
class ServerAddress:
    """Where the adb server listens.

    `is_default` marks `DEFAULT_SERVER`, the address of a user who chose none,
    which is the only case where uiprobe may start adb. A copy with another
    host or port keeps the mark, so `AdbClient` starts adb only when the whole
    address equals `DEFAULT_SERVER`.
    """

    host: str
    port: int
    is_default: bool = False

    def __post_init__(self) -> None:
        # type() and not isinstance(): an object may claim another class.
        if not issubclass(type(self.host), str):
            msg = f"host must be a string, not {type(self.host).__name__}"
            raise TypeError(msg)
        if issubclass(type(self.port), bool) or not issubclass(type(self.port), int):
            msg = f"port must be an int, not {type(self.port).__name__}"
            raise TypeError(msg)
        # A plain int: a subclass may compare, or equal DEFAULT_SERVER, as it likes.
        port = int.__index__(self.port)
        if not 1 <= port <= 65535:
            msg = f"invalid port {port} (expected 1-65535)"
            raise ValueError(msg)
        # Normalizes "localhost"; the fields are frozen, so set them directly.
        host = _literal_host(self.host, "adb server address")
        for name, value in (("host", host), ("port", port)):
            object.__setattr__(self, name, value)

    def __str__(self) -> str:
        host = f"[{self.host}]" if ":" in self.host else self.host
        return f"tcp:{host}:{self.port}"


def _literal_host(host: str, source: str, *, bracketed: bool = False) -> str:
    """Return `host` as an IP address literal, mapping ``localhost`` to 127.0.0.1.

    A bracketed IPv6 literal may carry a zone (``fe80::1%eth0`` or
    ``fe80::1%3``); the zone is kept in the result. Only its form is checked
    here: whether the interface exists now is seen when connecting, since a
    VPN that is down is not a wrong address. Host names are refused so that
    connecting never makes a DNS query.

    Raises:
        ValueError: `host` is not an IP address literal or ``localhost``, or
            its zone cannot be the name or number of an interface.
    """
    ip: ipaddress.IPv4Address | ipaddress.IPv6Address | None
    if host.lower() == "localhost" and not bracketed:
        return "127.0.0.1"
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None
    if bracketed and not isinstance(ip, ipaddress.IPv6Address):
        ip = None  # brackets are for IPv6 literals only
    if ip is None:
        msg = (
            f"{source}: host {host!r} is not accepted; use an IP address "
            "(IPv6 in brackets) or localhost, because host names are never resolved"
        )
        raise ValueError(msg)
    if (
        isinstance(ip, ipaddress.IPv6Address)
        and ip.scope_id
        and not _is_zone(ip.scope_id)
    ):
        msg = (
            f"{source}: the zone of host {host!r} is not the name or number of a"
            " network interface"
        )
        raise ValueError(msg)
    return str(ip)


def _start_server_environment() -> dict[str, str]:
    """Return the environment for ``adb start-server``: no address, mDNS off."""
    env = {k: v for k, v in os.environ.items() if k not in _ADDRESS_VARIABLES}
    env["ADB_MDNS"] = "0"
    return env


def _is_zone(zone: str) -> bool:
    """Whether `zone` has the form of an interface name or number."""
    return len(zone) <= _ZONE_MAX_LENGTH and _ZONE_PATTERN.fullmatch(zone) is not None


def _scope_index(zone: str) -> int | None:
    """Return the interface index for an IPv6 zone, or None if there is none."""
    if not _is_zone(zone):
        return None
    if zone.isdigit():
        return int(zone)
    try:
        return socket.if_nametoindex(zone)
    except (OSError, ValueError):
        return None


DEFAULT_SERVER = ServerAddress("127.0.0.1", DEFAULT_PORT, is_default=True)


class _Socket(socket.socket):
    """A socket whose reads can have an end in time besides their timeout.

    The timeout is the silence allowed, so an answer that comes in small pieces
    can take any time. `until`, a reading of `time.perf_counter`, ends the
    waiting of all reads together (see `_recv`).
    """

    until: float | None = None


def _new_socket(family: socket.AddressFamily) -> _Socket:
    return _Socket(family, socket.SOCK_STREAM)


def _parse_port(text: str, source: str) -> int:
    """Read a port: 1 to 5 ASCII digits, from 1 to 65535 (``05037`` is 5037)."""
    port = ascii_int(text) if len(text) <= MAX_PORT_DIGITS else None
    if port is None or not 1 <= port <= 65535:
        msg = f"{source}: invalid port {text!r} (expected 1-65535)"
        raise ValueError(msg)
    return port


def _parse_tcp_address(value: str, source: str) -> ServerAddress:
    """Parse ``tcp:HOST:PORT``; HOST may be a bracketed IPv6 literal."""
    prefix = "tcp:"
    rest = value[len(prefix) :] if value.startswith(prefix) else None
    if rest is None:
        msg = f"{source}: invalid address {value!r} ({_ADDRESS_FORMAT})"
        raise ValueError(msg)
    bracketed = False
    if rest.startswith("["):
        host, bracket, tail = rest[1:].partition("]")
        port_text = tail[1:] if bracket and tail.startswith(":") else ""
        bracketed = True
    else:
        host, _, port_text = rest.rpartition(":")
        if ":" in host:
            host = ""
    if not host or not port_text:
        msg = f"{source}: invalid address {value!r} ({_ADDRESS_FORMAT})"
        raise ValueError(msg)
    port = _parse_port(port_text, source)
    return ServerAddress(_literal_host(host, source, bracketed=bracketed), port)


def resolve_server_address(
    adb_server: str | None = None, environ: Mapping[str, str] | None = None
) -> ServerAddress:
    """Pick the adb server address, as adb does.

    Order: the argument, ``ADB_SERVER_SOCKET``, ``ANDROID_ADB_SERVER_ADDRESS``
    (the host; the port is ``ANDROID_ADB_SERVER_PORT``, else 5037),
    ``ANDROID_ADB_SERVER_PORT`` alone (a port on 127.0.0.1), then
    `DEFAULT_SERVER`. A non-empty ``ADB_SERVER_SOCKET`` is the whole answer:
    the other two variables are then not read, even when they are malformed.
    ``ANDROID_ADB_SERVER_PORT`` is checked before ``ANDROID_ADB_SERVER_ADDRESS``.
    Only empty environment values count as unset: an empty argument is a
    malformed address. Every port is 1 to 5 ASCII digits, from 1 to 65535.

    ``ANDROID_ADB_SERVER_ADDRESS`` holds only a host: an IPv4 address, an IPv6
    address in square brackets (``[::1]``, also with a zone such as
    ``[fe80::1%eth0]``) or ``localhost`` (127.0.0.1, not looked up). A host
    name, an IPv6 address without brackets, a bracketed IPv4 address or
    ``[localhost]`` and a value with a port are refused, so that no address
    other than adb's own is used.

    Raises:
        TypeError: The argument is not a string.
        ValueError: A value is malformed; the message names its source. For a
            variable it is an `AdbVariableError`, which carries the name.
    """
    env = os.environ if environ is None else environ
    if adb_server is not None:
        if not isinstance(adb_server, str):
            msg = f"adb_server must be a string, not {type(adb_server).__name__}"
            raise TypeError(msg)
        return _parse_tcp_address(adb_server, "adb server argument")
    if socket_value := env.get("ADB_SERVER_SOCKET"):
        with _read_from("ADB_SERVER_SOCKET"):
            return _parse_tcp_address(socket_value, "ADB_SERVER_SOCKET")
    port: int | None = None
    if port_value := env.get("ANDROID_ADB_SERVER_PORT"):
        with _read_from("ANDROID_ADB_SERVER_PORT"):
            port = _parse_port(port_value, "ANDROID_ADB_SERVER_PORT")
    if host_value := env.get(_ADB_ADDRESS_VARIABLE):
        with _read_from(_ADB_ADDRESS_VARIABLE):
            host = _address_variable_host(host_value)
        return ServerAddress(host, DEFAULT_PORT if port is None else port)
    if port is not None:
        return ServerAddress("127.0.0.1", port)
    return DEFAULT_SERVER


def _address_variable_host(value: str) -> str:
    """Read the host of ``ANDROID_ADB_SERVER_ADDRESS`` (see `resolve_server_address`).

    adb builds ``tcp:HOST:PORT`` from this variable and reads the host and the
    port of that again, so an IPv6 address is accepted only in brackets, where
    it cannot be read two ways.

    Raises:
        ValueError: The value is not accepted; nothing has been contacted.
    """
    bracketed = len(value) >= 2 and value.startswith("[") and value.endswith("]")
    inner = value[1:-1] if bracketed else value
    try:
        host = _literal_host(inner, _ADB_ADDRESS_VARIABLE, bracketed=bracketed)
    except ValueError:
        host = None
    if host is None or (":" in host and not bracketed):
        raise ValueError(_ADDRESS_VARIABLE_MESSAGE.format(value=value))
    return host


def _named_adb(value: str | os.PathLike[str], source: str, path_value: str) -> Path:
    """Return the absolute path of the adb that `value` names.

    A name without a directory is searched in `path_value` (see
    `_search_path`), never in the current directory. Anything else is a path
    to the file. The result is absolute, so that the file that is run is the
    file that was checked.

    Raises:
        ValueError: There is no such file, or it cannot be run as adb.
    """
    text = os.fspath(value)
    path = Path(text)
    if text and not os.path.dirname(text):  # noqa: PTH120 - Path("./adb") is "adb"
        return _adb_on_path(text, source, path_value)
    if not _is_file(path):
        msg = f"{source}: not an existing file: {_shown(str(path))}"
        raise ValueError(msg)
    _check_windows_name(path, source)
    if not os.access(path, os.X_OK):
        msg = f"{source}: not an executable file: {_shown(str(path))}"
        raise ValueError(msg)
    if os.path.basename(text) in {"", "."}:  # noqa: PTH119 - `Path` drops that end
        # A path that ends in a separator names a directory, and this is a file.
        msg = f"{source}: not an existing file: {_shown(text)}"
        raise ValueError(msg)
    return path.absolute()


def _adb_on_path(name: str, source: str, path_value: str) -> Path:
    """Find the adb called `name` in `path_value`, or raise `ValueError`."""
    if sys.platform == "win32":
        if not Path(name).suffix:
            name += ".exe"
        _check_windows_name(Path(name), source)
    found = _search_path(path_value, name)
    if found is None:
        msg = (
            f"{source}: no executable {name!r} on PATH (a file in the current"
            f" directory is written with its directory, as in ./{_shown(name)})"
        )
        raise ValueError(msg)
    return found


def _check_windows_name(path: Path, source: str) -> None:
    """On Windows, accept only an ``.exe`` file.

    A ``.bat`` or ``.cmd`` file is run by ``cmd.exe``, which reads the
    arguments by its own rules and looks for commands in the current
    directory first.
    """
    if sys.platform == "win32" and path.suffix.lower() != ".exe":
        msg = f"{source}: on Windows adb must be an .exe file: {_shown(str(path))}"
        raise ValueError(msg)


def _is_file(path: Path) -> bool:
    """Whether `path` is a file; False when its directory cannot be read.

    `Path.is_file` raises `PermissionError` for that before Python 3.14.
    """
    return os.path.isfile(path)  # noqa: PTH113


def _is_executable(path: Path) -> bool:
    """Whether `path` is a file that this user has permission to execute."""
    return _is_file(path) and os.access(path, os.X_OK)


def _search_path(path_value: str, name: str) -> Path | None:
    """Find the executable `name` in the absolute directories of `path_value`.

    Unlike `shutil.which`, this never looks in the current directory, which
    Windows searches first, and it skips relative and empty PATH entries.
    Quotes around an entry are removed on Windows only; elsewhere they belong to
    the name, as for the shell.
    """
    for entry in path_value.split(os.pathsep):
        directory = Path(entry.strip('"') if sys.platform == "win32" else entry)
        if not entry or not directory.is_absolute():
            continue
        candidate = directory / name
        if _is_executable(candidate):
            return candidate
    return None


def find_adb(
    adb: str | os.PathLike[str] | None = None,
    environ: Mapping[str, str] | None = None,
    *,
    tool_variable: str | None = None,
) -> Path | None:
    """Locate the adb executable without running it.

    Order: the argument, the tool's own variable `tool_variable` when the
    caller names one (uiprobe's tools name ``UIPROBE_ADB``), ``ADBWIRE_ADB``,
    ``adb`` on PATH (absolute entries only), then ``platform-tools/adb`` under
    ``ANDROID_HOME`` and ``ANDROID_SDK_ROOT`` (absolute values only; a relative
    one is not used). On PATH and under these two, a file without
    permission to execute it is skipped. The result is an absolute path.

    An argument or a variable holds the path of the file, or a name without a
    directory (``adb``), which is searched on PATH by the same rule and never
    in the current directory; ``./adb`` is the file there. (`pathlib` drops a
    leading ``./``, so ``Path("./adb")`` is such a name too.) On Windows only
    an ``.exe`` file is accepted, and a name without a suffix gets ``.exe``.

    Returns:
        The path, or None when adb cannot be found.

    Raises:
        TypeError: The argument is neither a string nor a path.
        ValueError: The argument or a variable that names adb is not an
            existing file that can be executed, is a name that is not on PATH,
            or is not an ``.exe`` file on Windows; the message names it. A
            wrong tool variable is an error even when ``ADBWIRE_ADB`` is
            right. An empty argument is an error; an empty variable is unset.
            For a variable it is an `AdbVariableError`, which carries the name.
    """
    env = os.environ if environ is None else environ
    path_value = env.get("PATH", "")
    if adb is not None:
        return _named_adb(adb, "adb argument", path_value)
    for variable in adb_variables(tool_variable):
        if configured := env.get(variable):
            with _read_from(variable):
                return _named_adb(configured, _shown(variable), path_value)
    name = "adb.exe" if sys.platform == "win32" else "adb"
    if on_path := _search_path(path_value, name):
        return on_path
    for variable in ("ANDROID_HOME", "ANDROID_SDK_ROOT"):
        root = Path(env.get(variable, ""))
        candidate = root / "platform-tools" / name
        if root.is_absolute() and _is_executable(candidate):
            return candidate
    return None


@dataclass(frozen=True, slots=True)
class DeviceInfo:
    """One line of ``adb devices -l``.

    `serial_exact` is False when the server sent a serial that is not UTF-8. It
    says nothing about a plain space or a line feed in a serial, which cannot be
    told from the end of the serial or of the line.
    `serial` then has U+FFFD where bytes could not be read. A request by it does
    not reach this device, and can reach another one whose real serial looks the
    same: use the `transport_id`, when there is one.
    """

    serial: str
    state: str
    model: str | None = None
    product: str | None = None
    device: str | None = None
    transport_id: int | None = None
    serial_exact: bool = True


def ascii_int(text: str) -> int | None:
    """Return `text` as an int when it is 1 to 9 ASCII digits, else None.

    The length limit keeps `int` away from the huge strings it refuses to parse
    (Python raises `ValueError` above 4300 digits).
    """
    if text.isascii() and text.isdigit() and len(text) <= MAX_INT_DIGITS:
        return int(text)
    return None


def _split_serial(line: str) -> tuple[str, list[str]] | None:
    """Split a ``devices -l`` line into the serial and the tokens after it; None
    for a line whose serial is not sure.

    adb begins a line with the serial and separates with plain spaces. White
    space of other kinds belongs to the text beside it: without that, two devices
    could seem to have the same serial, or one could seem ready that is not.
    """
    if line.startswith(_NO_SERIAL):
        serial, rest = _NO_SERIAL, line.removeprefix(_NO_SERIAL)
        if not rest.startswith(" "):
            return None
    else:
        serial, _, rest = line.partition(" ")  # empty when a space comes first
    tokens = [token for token in rest.removesuffix("\r").split(" ") if token]
    return (serial, tokens) if serial else None


def _parse_device_line(line: str) -> DeviceInfo | None:
    head = _split_serial(line)
    if head is None:
        return None
    serial, tokens = head
    split = next(
        (i for i, t in enumerate(tokens) if _FIELD_TOKEN.match(t)), len(tokens)
    )
    state = " ".join(tokens[:split])
    # White space alone, or a property behind it, is no state.
    said = state.lstrip()
    if not said or _FIELD_TOKEN.match(said):
        return None
    fields = dict(t.split(":", 1) for t in tokens[split:] if ":" in t)
    return DeviceInfo(
        serial=serial,
        state=state,
        model=fields.get("model"),
        product=fields.get("product"),
        device=fields.get("device"),
        transport_id=ascii_int(fields.get("transport_id", "")),
    )


def parse_devices_l(text: str) -> list[DeviceInfo]:
    """Parse the output of ``host:devices-l``.

    The state may contain spaces (``no permissions (...)``): it is everything
    after the serial up to the first token that looks like a ``key:value``
    field, whatever the key. Unknown keys are ignored and lines that cannot be
    parsed are skipped, also one that begins with a space. A line ends at a line
    feed, and a carriage return at its end is dropped. Only plain spaces separate:
    white space of other kinds stays in the serial, the state or the value.
    The serial of a device without one is the literal ``(no serial number)``.
    `serial_exact` is always True here: a text no longer shows what the server
    sent. `parse_devices` takes the bytes and shows it.
    """
    devices = (_parse_device_line(line) for line in text.split("\n"))
    return [device for device in devices if device is not None]


def parse_devices(raw: bytes) -> list[DeviceInfo]:
    """Parse the answer of the adb server to ``host:devices-l``, as bytes.

    `AdbClient.devices` uses it. It opens no connection, so code that asks the
    server in its own way can use it too. `raw` is what follows the status OKAY
    and the length; the text of a FAIL is no list and must not come here.

    The rules are those of `parse_devices_l`: a line without a serial and a state
    is skipped, and an empty answer gives an empty list. Besides, `serial_exact`
    is False for a serial that is not valid UTF-8. It says nothing else: a serial
    is not checked for its length or for control characters, and a device is
    listed also when `adbwire.select.select_device` refuses it.
    """
    # Bytes that are not UTF-8 end no line in either reading, so the lines of
    # the two match.
    shown = raw.decode("utf-8", "replace").split("\n")
    marked = raw.decode("utf-8", "surrogateescape").split("\n")
    devices: list[DeviceInfo] = []
    for line, original in zip(shown, marked, strict=True):
        device = _parse_device_line(line)
        head = _split_serial(original)
        if device is None or head is None:
            continue
        if any("\udc80" <= char <= "\udcff" for char in head[0]):
            device = replace(device, serial_exact=False)
        devices.append(device)
    return devices


def quote_args(*args: str) -> str:
    """Join arguments into one device shell command line, quoted."""
    return shlex.join(args)


def _parse_hex4(raw: bytes) -> int | None:
    return int(raw, 16) if _HEX4.fullmatch(raw) else None


# Seconds up to which a timeout is plainly one that every system accepts.
_PLAIN_TIMEOUT: Final = 1_000_000

WAIT_SLICE: Final = 0.25
"""Longest single blocking wait on the adb socket, in seconds.

A blocking socket call may not be interrupted by Ctrl+C on Windows until it
returns. Every wait is therefore made in slices of this length, so that the
interpreter regains control (and can raise KeyboardInterrupt) at least this
often. The logical timeout is kept by the helpers below, not by the slice.
"""

# What a non-blocking connect returns while the connection is being made.
# EINTR: a Python signal handler that does not raise ran, and the kernel keeps
# connecting in the background.
_CONNECT_PENDING: Final = frozenset(
    {getattr(errno, "WSAEWOULDBLOCK", errno.EWOULDBLOCK)}
    if sys.platform == "win32"
    else {errno.EINPROGRESS, errno.EALREADY, errno.EINTR}
)


def _os_error(code: int) -> OSError:
    """An `OSError` for the socket error `code`, with a readable message."""
    message = os.strerror(code)
    if sys.platform == "win32" and message.startswith("Unknown error"):
        # The C runtime does not know Winsock codes such as 10061.
        message = f"Winsock error {code}"
    return OSError(code, message)


def _recv(sock: socket.socket, size: int) -> bytes:
    """Like ``sock.recv(size)``, waiting in slices of `WAIT_SLICE`.

    The timeout is the one `sock` has: the silence allowed before data arrives.
    It is measured from the call, so each call (that is, each arrival of data)
    starts it again. When `sock` has a time `until`, no read waits beyond that
    either. `TimeoutError` is raised once the time has passed, and `sock` has
    its own timeout again whatever happens. With a timeout of 0 nothing is
    waited for, so `until` does not count.

    What has arrived is returned also when the time passed meanwhile: that
    happens when this process was paused (a host waking from sleep), and the
    next read ends. `_connect_sliced` does the same.
    """
    timeout = sock.gettimeout()
    if timeout is not None and timeout <= 0:
        return sock.recv(size)  # non-blocking: nothing to slice
    deadline = None if timeout is None else time.perf_counter() + timeout
    until: float | None = getattr(sock, "until", None)
    if until is not None:
        deadline = until if deadline is None else min(deadline, until)
    try:
        while True:
            if deadline is None:
                piece = WAIT_SLICE
            else:
                piece = min(WAIT_SLICE, deadline - time.perf_counter())
                if piece <= 0:
                    msg = "timed out"
                    raise TimeoutError(msg)
            sock.settimeout(piece)
            try:
                return sock.recv(size)
            except TimeoutError as exc:
                if exc.errno is not None:  # a real ETIMEDOUT, not a slice ending
                    raise
    finally:
        sock.settimeout(timeout)


def _connect_sliced(
    sock: socket.socket,
    address: tuple[str, int] | tuple[str, int, int, int],
    timeout: float,
) -> None:
    """Connect `sock` to `address`, waiting in slices of `WAIT_SLICE`.

    Raises `TimeoutError` when the connection is not made within `timeout`
    seconds, or `OSError` when it fails. `sock` is left with `timeout`.
    """
    sock.settimeout(0.0)  # non-blocking
    try:
        status = sock.connect_ex(address)
        if status != 0 and status not in _CONNECT_PENDING:
            raise _os_error(status)
        if status != 0:
            deadline = time.perf_counter() + timeout
            selector = selectors.DefaultSelector()
            try:
                selector.register(sock, selectors.EVENT_WRITE)
                while True:
                    piece = min(WAIT_SLICE, deadline - time.perf_counter())
                    if piece <= 0:
                        # The deadline can pass while this process is paused
                        # (a host waking from sleep, a loaded machine), even
                        # before the first wait. A connect that completed in
                        # the meantime is not a timeout, so look once more.
                        if selector.select(0):
                            break
                        msg = "timed out"
                        raise TimeoutError(msg)
                    # Not select.select: it raises ValueError for a descriptor
                    # of 1024 or more on POSIX. On Windows the selector's
                    # select() also reports the exceptional set (a failed
                    # connect) as writable.
                    if selector.select(piece):
                        break
            finally:
                selector.close()
            error = sock.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR)
            if error:
                raise _os_error(error)
    finally:
        sock.settimeout(timeout)


def _timeout_error(
    message: str, sock: socket.socket, request: str | None, *, stage: str | None = None
) -> AdbError:
    """Build the error for a timeout, reporting the timeout `sock` had.

    `stage` is "output" only for a timeout while reading a service's output
    (after its OKAY); a timeout in the request/OKAY handshake has no stage.
    """
    details: dict[str, object] = {
        "reason": "timeout",
        "timeout_seconds": sock.gettimeout(),
    }
    if request is not None:
        details["request"] = request
    if stage is not None:
        details["stage"] = stage
    return AdbError(message, details=details)


def _request_details(request: str | None) -> dict[str, object] | None:
    return None if request is None else {"request": request}


def _read_exact(sock: socket.socket, size: int, request: str | None = None) -> bytes:
    """Read exactly `size` bytes or raise `AdbError` (carrying `request`)."""
    answer = bytearray()
    try:
        while len(answer) < size:
            chunk = _recv(sock, size - len(answer))
            if not chunk:
                msg = "adb server closed the connection before the response ended"
                raise AdbError(msg, details=_request_details(request))
            answer += chunk
    except TimeoutError as exc:
        message = "timed out waiting for the adb server"
        raise _timeout_error(message, sock, request) from exc
    except OSError as exc:
        msg = f"connection to the adb server failed: {exc}"
        raise AdbError(msg, details=_request_details(request)) from exc
    return bytes(answer)


def _read_to_eof(sock: socket.socket, request: str, limit: int | None = None) -> bytes:
    """Read until the server closes the connection, at most `limit` bytes
    (`MAX_OUTPUT_BYTES` when None)."""
    limit = MAX_OUTPUT_BYTES if limit is None else limit
    # One buffer: a list of pieces costs far more than its bytes when each
    # piece is small.
    output = bytearray()
    try:
        # One byte over the limit is enough to see that there is more.
        while chunk := _recv(sock, min(65536, limit - len(output) + 1)):
            if len(output) + len(chunk) > limit:
                msg = f"output from the device is larger than {limit} bytes"
                raise AdbError(msg, details={"request": request})
            output += chunk
    except TimeoutError as exc:
        message = "timed out reading output from the adb server"
        raise _timeout_error(message, sock, request, stage="output") from exc
    except OSError as exc:
        msg = f"connection to the adb server failed: {exc}"
        raise AdbError(msg, details={"request": request}) from exc
    return bytes(output)


def _as_bytes(view: memoryview) -> memoryview:
    """The bytes of `view`, so that its length counts bytes and not items of
    another size; copied only when the view cannot show them itself."""
    try:
        return view.cast("B")
    except (TypeError, ValueError):  # with gaps, empty, or of a foreign format
        return memoryview(view.tobytes())


def _add_data(frames: list[bytes], data: bytes | bytearray | memoryview) -> None:
    """Add the content of a file to `frames`, in the pieces that the sync
    service takes; this frame keeps nothing of it (see `_push_content`)."""
    piece: bytes | bytearray | memoryview = b""
    try:
        for start in range(0, len(data), SYNC_CHUNK):
            piece = data[start : start + SYNC_CHUNK]
            frames.append(b"DATA" + len(piece).to_bytes(4, "little") + piece)
    finally:
        del data, piece


def _push_content(
    remote_path: str, data: bytes | bytearray | memoryview, mode: int, mtime: int
) -> bytes:
    """Check the arguments of a push and return all that is sent for it.

    Nothing of `data` is left in this frame when it raises: a view of it that
    an error's traceback keeps would stop the caller from closing or resizing
    the buffer behind it, and a copy would live as long as the error.
    """
    frames: list[bytes] | None = None
    try:
        remote_path = _plain_text(remote_path, "remote_path")
        # type() and not isinstance(): an object may claim another class.
        if not issubclass(type(data), (bytes, bytearray, memoryview)):
            # Checked here, not by the frames: empty text would send an empty file.
            msg = (
                "data must be bytes, bytearray or memoryview,"
                f" not {type(data).__name__}"
            )
            raise TypeError(msg)
        if (
            not remote_path.startswith("/")
            or any(char in remote_path for char in ",\n\0")
            or len(remote_path.encode("utf-8")) > MAX_REMOTE_PATH
        ):
            shown = ascii(remote_path[:80])
            msg = (
                f"not a device file path: {shown} (it must start with /, have no"
                f" comma, line feed or NUL, and be at most {MAX_REMOTE_PATH} bytes)"
            )
            raise ValueError(msg)
        spec = f"{remote_path},{mode:d}".encode()
        done = b"DONE" + (mtime & 0xFFFFFFFF).to_bytes(4, "little")
        frames = [b"SEND" + len(spec).to_bytes(4, "little") + spec]
        if issubclass(type(data), memoryview):
            with memoryview(data) as given, _as_bytes(given) as view:
                _add_data(frames, view)
        else:
            _add_data(frames, data)
        frames.append(done)
        return b"".join(frames)
    finally:
        del data
        if frames is not None:
            frames.clear()


def _read_length_prefixed(sock: socket.socket, request: str) -> bytes:
    field = _read_exact(sock, 4, request)
    length = _parse_hex4(field)
    if length is None:
        msg = "adb server sent an invalid length"
        raise AdbError(msg, details={"request": request, "length": field.hex()})
    return _read_exact(sock, length, request)


def _plain_text(value: object, name: str) -> str:
    """`value` as a plain str, or `TypeError` when it is no string.

    Sent through an f-string as it is, ``b"x"`` would become ``b'x'``, and a
    str subclass could write itself another way.
    """
    # type() and not isinstance(): an object may claim another class.
    if not issubclass(type(value), str):
        msg = f"{name} must be a string, not {type(value).__name__}"
        raise TypeError(msg)
    return str.__str__(value)


def _encode_request(request: str) -> bytes:
    """Return the bytes of `request`, or raise `ValueError` when it cannot be
    sent: it is too long, or not all of it can be written as UTF-8."""
    payload = request.encode("utf-8")
    if len(payload) > 0xFFFF:
        msg = "request is too long for the adb protocol"
        raise ValueError(msg)
    return payload


def _send_request(sock: socket.socket, request: str) -> str | None:
    """Send `request` and read the status.

    Returns:
        None for OKAY, or the server's message for FAIL.

    Raises:
        AdbError: The status is unknown or the exchange broke.
    """
    payload = _encode_request(request)
    try:
        sock.sendall(f"{len(payload):04x}".encode("ascii") + payload)
    except OSError as exc:
        msg = f"sending to the adb server failed: {exc}"
        raise AdbError(msg, details={"request": request}) from exc
    status = _read_exact(sock, 4, request)
    if status == b"OKAY":
        return None
    if status == b"FAIL":
        return _read_length_prefixed(sock, request).decode("utf-8", "replace")
    msg = "adb server sent an unknown status"
    raise AdbError(msg, details={"request": request, "status": status.hex()})


def _fail(request: str, message: str) -> AdbError:
    return AdbError(
        f"adb server refused the request: {_shown(message)}",
        details={"request": request, "message": message},
    )


def _transport_error(serial: str, message: str, request: str) -> AdbwireError:
    """The error of a refused `request` that selects the device."""
    lowered = message.lower()
    details = {"serial": serial, "message": message}
    if "not found" in lowered or "no device" in lowered:
        return DeviceNotFoundError(f"device {serial!r} not found", details=details)
    if "unauthorized" in lowered:
        return DeviceUnauthorizedError(
            f"device {serial!r} is unauthorized", details=details
        )
    if "offline" in lowered:
        return DeviceOfflineError(f"device {serial!r} is offline", details=details)
    return _fail(request, message)


class ExecStream:
    """An open ``exec:`` service that can be written to and read from.

    The bytes sent become the command's standard input; what it prints (output
    and errors together, as the raw ``exec:`` service has no terminal) is read
    back. Input stays open until `close`: the command never sees an end of
    input before that. Use it as a context manager.
    """

    def __init__(self, sock: socket.socket, request: str, timeout: float) -> None:
        self._sock = sock
        self._request = request
        self._timeout = timeout
        self._pending = b""

    def __enter__(self) -> ExecStream:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def send(self, data: bytes) -> None:
        """Send `data` to the command's input.

        Raises:
            AdbError: The connection broke.
        """
        try:
            self._sock.sendall(data)
        except OSError as exc:
            msg = f"sending to the adb server failed: {exc}"
            raise AdbError(msg, details=self._broken(exc)) from exc

    def _broken(self, exc: OSError) -> dict[str, object]:
        """The details of a failed read or write of the stream.

        A connection that was reset, aborted or closed by the other side (the
        command ended and the connection went with it) has ``reason``
        ``stream_reset``. How the host reports that differs: a closed
        connection with unread data is an end of input on one system and a
        reset on another (Windows), so both are the same here. Any other
        error has no reason.
        """
        details: dict[str, object] = {"request": self._request}
        if isinstance(
            exc, ConnectionResetError | ConnectionAbortedError | BrokenPipeError
        ):
            details["reason"] = STREAM_RESET
        return details

    def read_line(self, timeout: float | None = None) -> bytes | None:
        """Read one line of output, without its line feed (or CR before it).

        Returns None when the output has ended and nothing is left; the last
        line without a line feed is returned as it is. `timeout` is the
        most time the call may take (seconds; partial reads do not extend
        it), by default the client's.

        Raises:
            AdbError: The line did not end within the timeout, it is
                longer than `MAX_STREAM_LINE` bytes, or the connection broke.
        """
        wait = self._timeout if timeout is None else timeout
        old = self._sock.gettimeout()
        try:
            return self._line(time.perf_counter() + wait)
        finally:
            self._sock.settimeout(old)

    def _line(self, until: float) -> bytes | None:
        """Read one line before the absolute time `until` (partial reads do not
        extend it)."""
        while True:
            end = self._pending.find(b"\n")
            if end >= 0 and end <= MAX_STREAM_LINE:
                line, self._pending = self._pending[:end], self._pending[end + 1 :]
                return line.removesuffix(b"\r")
            if end >= 0 or len(self._pending) > MAX_STREAM_LINE:
                msg = f"output from the device has a line over {MAX_STREAM_LINE} bytes"
                raise AdbError(msg, details={"request": self._request})
            try:
                left = until - time.perf_counter()
                if left <= 0:
                    msg = "timed out"
                    raise TimeoutError(msg)
                self._sock.settimeout(left)
                chunk = _recv(self._sock, 4096)
            except TimeoutError as exc:
                message = "timed out reading output from the adb server"
                raise _timeout_error(
                    message, self._sock, self._request, stage="output"
                ) from exc
            except OSError as exc:
                msg = f"connection to the adb server failed: {exc}"
                raise AdbError(msg, details=self._broken(exc)) from exc
            if not chunk:
                rest, self._pending = self._pending, b""
                return rest.removesuffix(b"\r") if rest else None
            self._pending += chunk

    def close(self) -> None:
        """Close the connection: the command's input ends."""
        self._sock.close()


class _StartFailure(NamedTuple):
    """Why ``adb start-server`` did not start a server.

    `exit_status` is None when adb could not be run or did not end in time.
    """

    reason: str
    exit_status: int | None = None
    output: str = ""


def _check_start_limits(timeout: object, output_limit: object) -> None:
    if timeout is not None:
        if isinstance(timeout, bool) or not isinstance(timeout, int | float):
            msg = f"start_timeout must be a number, not {type(timeout).__name__}"
            raise TypeError(msg)
        if not 0 < timeout <= MAX_START_TIMEOUT:
            msg = (
                f"start_timeout must be more than 0 and at most"
                f" {MAX_START_TIMEOUT:g} seconds, not {timeout!r}"
            )
            raise ValueError(msg)
    if isinstance(output_limit, bool) or not isinstance(output_limit, int):
        msg = f"start_output_limit must be an int, not {type(output_limit).__name__}"
        raise TypeError(msg)
    if output_limit < 0:
        msg = f"start_output_limit must not be negative, not {output_limit!r}"
        raise ValueError(msg)


class AdbClient:
    """Talks to the adb server at one address.

    The address has no default, so that no caller reaches 127.0.0.1:5037 by
    leaving it out while the environment names another server: pass what
    `resolve_server_address` returned, or `DEFAULT_SERVER` when that is meant.

    Every request uses a new connection. When the server is down, the client
    runs ``adb start-server`` once, but only if `start_server` is True, the
    address is `DEFAULT_SERVER`, and `adb_path` is known. `tool_variable` is
    the tool's own variable that names adb, if any: the message of a server
    that was not started because adb was not found names it before
    ``ADBWIRE_ADB``.

    `timeout` is the longest silence allowed while an answer is read. For the
    server's version and its device list it is also the time for the whole
    answer.

    `start_timeout` is the time, in seconds, for starting the server: for ``adb
    start-server`` and the looks for the server after it together. An adb that
    does not end in time is stopped. Creating and stopping that process can make
    it take longer than that, and leaves less time for the looks; on Windows it
    can take much longer, when a process that adb left behind keeps the output
    open. An adb whose output is still open when the time is over counts as one
    that did not end in time, also when it has ended itself.

    None gives adb 30 seconds. After an adb that ended with 0 the server
    is then looked for during 5 more, where one look can take the client's
    timeout. With or without a limit, there is one look after another exit
    status, and none after an adb that was stopped.

    When no server comes up, the details of `AdbServerUnavailableError` have
    what adb printed. `start_output_limit` is how many characters of it are
    kept, counted before they are escaped.

    Raises:
        TypeError: `start_server` is not a bool, `start_timeout` is neither a
            number nor None, or `start_output_limit` is not an int. A bool is no
            number here.
        ValueError: `start_timeout` is not more than 0 and at most
            `MAX_START_TIMEOUT`, or `start_output_limit` is negative.
        ValueError: `adb_path` is not absolute, or on Windows not an ``.exe``
            file. A relative path would be resolved when adb is run, against
            PATH or the current directory of that moment, and Windows runs a
            ``.bat`` or ``.cmd`` file through ``cmd.exe``. What `find_adb`
            returns is always accepted.
    """

    def __init__(
        self,
        address: ServerAddress,
        *,
        adb_path: Path | None = None,
        start_server: bool = True,
        timeout: float = 10.0,
        tool_variable: str | None = None,
        start_timeout: float | None = None,
        start_output_limit: int = START_OUTPUT_LIMIT,
    ) -> None:
        _check_start_limits(start_timeout, start_output_limit)
        if adb_path is not None:
            # A plain path: the file that is checked is the file that is run.
            adb_path = Path(adb_path)
            if not adb_path.is_absolute():
                msg = f"adb_path must be an absolute path, not {str(adb_path)!r}"
                raise ValueError(msg)
            _check_windows_name(adb_path, "adb_path")
        if type(start_server) is not bool:
            msg = f"start_server must be a bool, not {type(start_server).__name__}"
            raise TypeError(msg)
        self._address = address
        self._adb_path = adb_path
        self._start_server = start_server
        self._timeout = timeout
        self._start_attempted = False
        self._tool_variable = tool_variable
        self._start_timeout = start_timeout
        self._start_output_limit = start_output_limit
        # Set by `_run_start_server`: when the wait for the server ends (None:
        # `START_RETRY_SECONDS` after adb), and an ``adb start-server`` that
        # ended with 0, which `_connect` takes at once.
        self._start_until: float | None = None
        self._start_without_server: _StartFailure | None = None

    @property
    def address(self) -> ServerAddress:
        """The adb server this client talks to."""
        return self._address

    def stop_starting_server(self) -> None:
        """Never start the adb server from now on: a request that cannot
        connect fails with `AdbServerUnavailableError` instead of going to a
        newly started server (which numbers its transports anew)."""
        self._start_server = False

    def server_version(self) -> int:
        """Return the adb server protocol version."""
        raw = self._host_query("host:version")
        version = _parse_hex4(raw)
        if version is None:
            msg = "adb server sent an invalid version"
            raise AdbError(msg, details={"request": "host:version"})
        return version

    def devices(self) -> list[DeviceInfo]:
        """List the devices the server knows (``host:devices-l``)."""
        return parse_devices(self._host_query("host:devices-l"))

    def shell(
        self,
        serial: str,
        command: str,
        *,
        timeout: float | None = None,
        transport_id: int | None = None,
        _before_send: Callable[[], None] | None = None,
        _no_start: bool = False,
        _max_output: int | None = None,
    ) -> bytes:
        """Run `command` on the device with the ``shell:`` service.

        `timeout` replaces the client's timeout for reading the command's
        output (the longest silence allowed); the handshake keeps the client's.
        `transport_id`, when given, selects the device by that transport
        (``host:transport-id:N``) instead of by `serial`, so the request goes
        to that very connection or fails; `serial` then only names it in
        errors. `_before_send` is uiprobe's own check (not for callers): it is
        called on the connection after the transport was selected, right
        before the service request is written, and stops the request by
        raising. `_no_start`, also uiprobe's own, refuses to start an adb
        server for this request (``start_skipped`` ``in_launch``).
        `_max_output`, uiprobe's own too, is for a command that answers with a
        few short lines: the most output taken, instead of `MAX_OUTPUT_BYTES`,
        and the client's timeout is then one limit for reading the server's
        two answers and the output up to its end. It is not for use together
        with `timeout`.
        """
        return self._device_service(
            serial,
            f"shell:{_plain_text(command, 'command')}",
            timeout,
            transport_id,
            _before_send,
            no_start=_no_start,
            max_output=_max_output,
        )

    def exec_out(
        self,
        serial: str,
        command: str,
        *,
        timeout: float | None = None,
        transport_id: int | None = None,
    ) -> bytes:
        """Run `command` with the binary-safe ``exec:`` service.

        `timeout` and `transport_id` are as for `shell`.
        """
        service = f"exec:{_plain_text(command, 'command')}"
        return self._device_service(serial, service, timeout, transport_id)

    def open_exec(
        self,
        serial: str,
        command: str,
        *,
        timeout: float | None = None,
        transport_id: int | None = None,
        _before_send: Callable[[], None] | None = None,
    ) -> ExecStream:
        """Start `command` with the ``exec:`` service and keep it open.

        Unlike `exec_out` this returns at once with an `ExecStream`, through
        which input can be sent and output read while the command runs. The
        caller must close it. `timeout` is the time that one call of
        `ExecStream.read_line` can take by default (the client's timeout when
        None); `transport_id` and `_before_send` are as for `shell`.
        """
        service = f"exec:{_plain_text(command, 'command')}"
        if timeout is not None:
            # Added to a clock reading by `ExecStream.read_line`, for which 0
            # and less are a time that is already over.
            seconds = 0.0 + timeout
            if not seconds <= 0:
                self._check_timeout(seconds)
        sock = self._open_service(serial, service, transport_id, _before_send)
        return ExecStream(sock, service, self._timeout if timeout is None else timeout)

    def push(
        self,
        serial: str,
        remote_path: str,
        data: bytes | bytearray | memoryview,
        *,
        mode: int = 0o100600,
        mtime: int = 0,
        transport_id: int | None = None,
        _before_send: Callable[[], None] | None = None,
    ) -> None:
        """Write `data` to the file `remote_path` on the device (``sync:`` SEND).

        `mode` is the file's full mode (type and permissions) that the device
        is asked for; the default is a regular file only its owner can read
        and write. The device can give more: one with Android 16 gave the
        owner's rights to everybody. So push no secret, and do not trust a file
        that others could change; a ``chmod`` comes after they could open it.

        An existing file is replaced by the device's own sync service.
        `transport_id` and `_before_send` are as for `shell`; `_before_send`
        runs right before the sync service is requested.

        Raises:
            AdbError: The device refused the file (``details["message"]`` is
                the device's text), or the protocol broke.
        """
        request = "sync:"
        # Built before connecting: a wrong argument sends nothing.
        try:
            content = _push_content(remote_path, data, mode, mtime)
        finally:
            del data  # see `_push_content`
        try:
            with self._open_service(
                serial, request, transport_id, _before_send
            ) as sock:
                try:
                    sock.sendall(content)
                except OSError as exc:
                    msg = f"sending to the adb server failed: {exc}"
                    raise AdbError(msg, details={"request": request}) from exc
                status = _read_exact(sock, 8, request)
                if status[:4] == b"OKAY":
                    if status[4:] != bytes(4):
                        msg = "adb server sent a sync reply with a length other than 0"
                        raise AdbError(msg, details={"request": request})
                    with contextlib.suppress(OSError):
                        sock.sendall(b"QUIT" + bytes(4))
                    return
                if status[:4] == b"FAIL":
                    size = int.from_bytes(status[4:], "little")
                    if size > 4096:
                        msg = "adb server sent an invalid sync failure"
                        raise AdbError(msg, details={"request": request})
                    message = _read_exact(sock, size, request).decode(
                        "utf-8", "replace"
                    )
                    shown = _shown(message)
                    raise AdbError(
                        f"the device refused the file: {shown}",
                        details={"request": request, "message": message},
                    )
                msg = "adb server sent an unknown sync status"
                raise AdbError(
                    msg, details={"request": request, "status": status.hex()}
                )
        finally:
            del content  # an error that is kept would keep the whole file

    def _host_query(self, request: str) -> bytes:
        with self._connect() as sock:
            sock.until = time.perf_counter() + self._timeout
            message = _send_request(sock, request)
            if message is not None:
                raise _fail(request, message)
            return _read_length_prefixed(sock, request)

    @staticmethod
    def _transport_selector(serial: str, transport_id: int | None) -> str:
        if transport_id is None:
            return f"host:transport:{serial}"
        if isinstance(transport_id, bool) or not isinstance(transport_id, int):
            msg = f"transport_id must be an int, not {type(transport_id).__name__}"
            raise TypeError(msg)
        return f"host:transport-id:{transport_id:d}"

    def _open_service(
        self,
        serial: str,
        service: str,
        transport_id: int | None,
        before_send: Callable[[], None] | None,
    ) -> socket.socket:
        """Select the device, request `service` and return the open connection.

        The caller closes it. Nothing is left open when this raises.
        """
        serial = _plain_text(serial, "serial")  # errors name it as it is sent
        selector = self._transport_selector(serial, transport_id)
        _encode_request(selector)
        _encode_request(service)
        sock = self._connect()
        try:
            message = _send_request(sock, selector)
            if message is not None:
                raise _transport_error(serial, message, selector)
            if before_send is not None:
                before_send()  # the last check, on the selected connection
            message = _send_request(sock, service)
            if message is not None:
                raise _fail(service, message)
        except BaseException:
            sock.close()
            raise
        return sock

    def _device_service(
        self,
        serial: str,
        service: str,
        read_timeout: float | None,
        transport_id: int | None = None,
        before_send: Callable[[], None] | None = None,
        *,
        no_start: bool = False,
        max_output: int | None = None,
    ) -> bytes:
        # A wrong argument is refused before the server is contacted: an error
        # after the request would look as if nothing had been sent.
        serial = _plain_text(serial, "serial")  # errors name it as it is sent
        selector = self._transport_selector(serial, transport_id)
        _encode_request(selector)
        _encode_request(service)
        if read_timeout is not None:
            self._check_timeout(read_timeout)
        with self._connect(no_start=no_start) as sock:
            if max_output is not None:
                sock.until = time.perf_counter() + self._timeout
            message = _send_request(sock, selector)
            if message is not None:
                raise _transport_error(serial, message, selector)
            if before_send is not None:
                before_send()  # the last check, on the selected connection
            message = _send_request(sock, service)
            if message is not None:
                raise _fail(service, message)
            if read_timeout is not None:
                sock.settimeout(read_timeout)
            return _read_to_eof(sock, service, max_output)

    def _check_timeout(self, timeout: float) -> None:
        """Raise what ``settimeout(timeout)`` raises, without a connection.

        `TypeError` for what is not a number, `ValueError` for a negative
        number or NaN, `OverflowError` for infinity and what is too large for
        the system. `AdbServerUnavailableError` when there is no socket to try
        it on: going on unchecked could send a request and fail after it.
        """
        # Exactly these types: a subclass may compare as it likes.
        plain = type(timeout) is int or type(timeout) is float
        if plain and 0 <= timeout <= _PLAIN_TIMEOUT:
            return
        try:
            sock = _new_socket(socket.AF_INET)
        except OSError as exc:
            reason = f"cannot connect to the adb server: {exc}"
            raise self._unavailable(reason, None) from exc
        with sock:
            sock.settimeout(timeout)

    def _open(self, timeout: float | None = None) -> _Socket:
        """Connect within `timeout` seconds, by default the client's."""
        # Connect to the literal address with the matching family. Unlike
        # `socket.create_connection`, this never calls getaddrinfo.
        host = self._address.host
        address: tuple[str, int] | tuple[str, int, int, int] = (
            host,
            self._address.port,
        )
        if "%" in host:
            literal, _, zone = host.partition("%")
            scope = _scope_index(zone)
            if scope is None:
                # An OSError, as every other reason that the server cannot be
                # reached (see `_connect`).
                raise OSError(errno.ENODEV, f"no network interface {zone!r}")
            address = (literal, self._address.port, 0, scope)
        sock = _new_socket(socket.AF_INET6 if ":" in host else socket.AF_INET)
        try:
            _connect_sliced(
                sock, address, self._timeout if timeout is None else timeout
            )
            if timeout is not None:
                sock.settimeout(self._timeout)
            # Requests are short, and each waits for its answer.
            with contextlib.suppress(OSError):
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except BaseException:
            sock.close()
            raise
        return sock

    def _connect(self, *, no_start: bool = False) -> _Socket:
        """Connect to the server, starting it first when allowed."""
        # As `_connect_sliced` uses it: added to a clock reading (which refuses
        # None), then given to the socket.
        _ = 0.0 + self._timeout
        self._check_timeout(self._timeout)
        try:
            return self._open()
        except OSError as exc:
            reason = f"cannot connect to the adb server: {exc}"
        skipped = "in_launch" if no_start else self._start_blocker()
        failure: _StartFailure | None = None
        if skipped is None:
            failure = self._run_start_server()
            # Not kept on the client: it can hold paths and user names.
            ended, self._start_without_server = self._start_without_server, None
            if failure is None:
                sock = self._retry_open()
                if sock is not None:
                    return sock
                reason = "the adb server did not come up after start-server"
                failure = ended
            else:
                if failure.exit_status is not None:
                    # Another program may have started the server meanwhile,
                    # which makes this start fail: look once more.
                    with contextlib.suppress(OSError):
                        return self._open_after_start()
                reason = failure.reason
        raise self._unavailable(reason, skipped, failure)

    def _unavailable(
        self, reason: str, skipped: str | None, failure: _StartFailure | None = None
    ) -> AdbServerUnavailableError:
        """Build the error. What adb printed goes into the details only, never
        into the message: it can hold file paths and user names."""
        message = f"adb server is unavailable at {self._address}"
        details: dict[str, object] = {
            "address": str(self._address),
            "start_attempted": self._start_attempted,
            "reason": reason,
        }
        if skipped in _START_HINTS:
            details["start_skipped"] = skipped
            hint = (
                _adb_not_found_hint(self._tool_variable)
                if skipped == "adb_not_found"
                else _START_HINTS[skipped]
            )
            message += f" ({hint})"
        if failure is not None:
            if failure.exit_status is not None:
                details["start_exit_status"] = failure.exit_status
            if failure.output:
                details["start_output"] = failure.output
        return AdbServerUnavailableError(message, details=details)

    def _start_blocker(self) -> str | None:
        """Return why ``adb start-server`` may not run now, or None if it may."""
        if not self._start_server:
            return "disabled"
        if self._address != DEFAULT_SERVER:
            # Not the `is_default` mark alone (see `ServerAddress`).
            return "address_not_default"
        if start_blocked_by_environment():
            # Not reached through `resolve_server_address`, where a non-empty
            # variable always chooses the address; a second guard.
            return "address_not_default"
        if self._adb_path is None:
            return "adb_not_found"
        if self._start_attempted:
            return "already_attempted"
        return None

    def _run_start_server(self) -> _StartFailure | None:
        """Run ``adb start-server`` once; return what went wrong, if anything.

        The child gets ``ADB_MDNS=0`` so a server uiprobe starts does not send
        mDNS queries onto the local network, none of the variables that choose
        a server address, and an empty standard input, so that it cannot take
        what was typed or piped for the tool.
        """
        self._start_attempted = True
        limit = self._start_timeout
        if limit is not None:
            self._start_until = time.monotonic() + limit
        try:
            result = subprocess.run(
                [str(self._adb_path), "start-server"],
                check=False,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=START_SERVER_TIMEOUT if limit is None else limit,
                env=_start_server_environment(),
            )
        except (OSError, subprocess.SubprocessError) as exc:
            printed = ""
            if isinstance(exc, subprocess.TimeoutExpired):
                printed = self._start_output(exc.stderr, exc.stdout)
            return _StartFailure(
                f"adb start-server could not run: {exc}", output=printed
            )
        ended = _StartFailure(
            f"adb start-server exited with status {result.returncode}",
            result.returncode,
            self._start_output(result.stderr, result.stdout),
        )
        if result.returncode != 0:
            return ended
        self._start_without_server = ended  # in case no server comes up
        return None

    def _start_output(self, stderr: bytes | None, stdout: bytes | None) -> str:
        """What adb printed, cut and escaped. adb reports on stderr; stdout
        follows in case it has something."""
        printed = b"\n".join((stderr or b"", stdout or b""))
        text = printed.decode("utf-8", "replace").strip()
        return _escaped(text, self._start_output_limit)

    def _open_after_start(self) -> _Socket:
        """`_open`, but not beyond the end of `start_timeout`, when one is set.

        One look is always taken; it waits for nothing when no time is left.
        """
        if self._start_until is None:
            return self._open()
        left = max(self._start_until - time.monotonic(), 0.0)
        return self._open(min(left, self._timeout))

    def _retry_open(self) -> _Socket | None:
        deadline = self._start_until
        if deadline is None:
            deadline = time.monotonic() + START_RETRY_SECONDS
        while True:
            try:
                return self._open_after_start()
            except OSError:
                left = deadline - time.monotonic()
                if left <= 0:
                    return None
                if self._start_until is None:
                    time.sleep(START_RETRY_INTERVAL)
                else:
                    time.sleep(min(START_RETRY_INTERVAL, left))
