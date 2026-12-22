# adbwire

[![ci](https://github.com/NekoBend/adbwire/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/NekoBend/adbwire/actions/workflows/ci.yml) [![license](https://img.shields.io/badge/license-MIT-blue)](LICENSE) [![python](https://img.shields.io/badge/python-3.12%2B-blue)](#requirements)

adbwire is a small Python client for the adb server, the background process of the Android Debug Bridge that talks to devices and emulators. It speaks the adb server's protocol over one TCP connection per request: it lists the devices, chooses one, runs commands on it with the `shell:` and `exec:` services, and pushes files with the sync service.

adbwire is the adb layer of [uiprobe](https://github.com/NekoBend/uiprobe) and the tools built with it. It has no command of its own.

## Status

adbwire is alpha software: the Python API may change in any later version. This is a development snapshot, version 0.1.0a1.dev0; no alpha is tagged yet.

## What it does and does not do

- adbwire sends no input of its own. It never taps, swipes, presses keys or types text on a device; it runs only the commands and files its caller passes to it, and the reads it needs to list, describe, choose and prove a device (the device list, a few properties such as the API level, the serial number and the build fingerprint, and the kernel's boot id).
- A device object can be pinned (`pin=True` or `pin_transport()`). Before each request a pinned object checks in the server's device list that the pinned transport number still belongs to the same serial. It reads the device's identity (emulator or not, serial number, build fingerprint, boot id) when it is pinned and again after a failed request or a lost connection, and refuses to go on if another device answers. When the serial reappears on another transport, it sends that identity read to the candidate device, which is how it decides whether the candidate is the pinned device; no other request goes to it first. It does not notice a device that took over both the serial and the number when no request failed in between, nor a swap in the instant between the check and the request. Without a readable boot id the device cannot be proven again, so any such event ends the pin. Without a pin, requests go by serial.
- It connects only to the adb server, which is on `127.0.0.1:5037` unless you choose another address with an argument or with `ADB_SERVER_SOCKET`, `ANDROID_ADB_SERVER_ADDRESS` or `ANDROID_ADB_SERVER_PORT`, in adb's order; a form adbwire does not support (a host name, `tcp:PORT` without a host, `unix:`) is an error, never ignored. `AdbClient` itself does not choose its address from the variables; `resolve_server_address()`, `devices()`, `device_details()` and device objects do. When the first address found wins, the variables after it in that order are not read, so a malformed one among them is ignored. When an `AdbClient` decides whether it may start the server, it still treats a non-empty `ANDROID_ADB_SERVER_ADDRESS` as a chosen address, whatever endpoint the client was given. adbwire makes no other network connection and no DNS lookup: the host must be an IP address or `localhost`, which means `127.0.0.1` without a lookup.
- When it cannot connect, no address was chosen (writing `127.0.0.1:5037` out counts as choosing it), starting was not turned off (`start_server=False`) and adb was found, it runs `adb start-server`, at most once per client object. A pinned device object never starts a server. The call has a fixed argument list, an empty standard input and never goes through a shell. That server gets `ADB_MDNS=0`, so it sends no mDNS queries to the local network, and none of the variables that choose a server address; the rest of the environment is passed on unchanged. It keeps running afterwards, like any adb server.
- adbwire looks for adb in this order: its argument, the calling tool's own variable when the tool names one, `ADBWIRE_ADB`, `adb` on `PATH`, then `platform-tools/adb` under `ANDROID_HOME` and `ANDROID_SDK_ROOT`. An argument or a variable holds a path, or a name without a folder (`adb`) that is searched on `PATH`. An adb named by the argument or a variable that is missing, not executable or, on Windows, not an `.exe` file is a `ValueError`, and the search does not go on to the next source. On `PATH` and in the SDK folders such a file is skipped. An empty variable counts as unset. `AdbClient` takes `adb_path` only as an absolute path, and on Windows only as an `.exe` file; what `find_adb()` returns always qualifies.
- adb is looked for only when the server may be started, or when the argument is given. On Windows the name `adb` means `adb.exe`. `Path("./adb")` is the bare name, because pathlib drops the `./`, so pass the string `"./adb"` for a file in the current folder. The current folder is never searched implicitly; empty and relative `PATH` entries are ignored, and so are relative SDK folders.
- It uses only the Python standard library.

## Requirements

- Python 3.12 or newer.
- A device or emulator that an adb server can see. `adb` from the Android SDK Platform-Tools is needed only to start the server; a caller that uses an already running server does not need a local adb.
- No Python dependencies.

CI tests adbwire on Linux and Windows with Python 3.12, 3.13 and 3.14. macOS is not tested in CI yet.

## Installation

From the GitHub repository:

```sh
pip install git+https://github.com/NekoBend/adbwire.git
```

uiprobe currently ships its own copy of the adbwire package. Until uiprobe depends on this distribution instead, do not install both into one environment: they would claim the same files.

## Example

List the devices that the adb server knows, in every state, and choose the one to use: the serial given, else the one named in `ANDROID_SERIAL`, else the only ready device.

```python
from adbwire.select import devices, select_device

listed = devices()  # can start the adb server, as described above
for info in listed:
    print(info.serial, info.state, info.model)

device = select_device(listed)  # or select_device(listed, "emulator-5554")
print("using", device.serial)
```

An empty `ANDROID_SERIAL` counts as unset. With no serial requested, no ready device, or several, is an error. `devices(start_server=False)` never starts a server.

Failures passed to the caller raise a subclass of `adbwire.errors.AdbwireError`, whose `code` is a fixed string such as `device_not_found` or `adb_server_unavailable`. Reads of optional properties for `device_details()` can fail without failing the listing; the value is then `None`. A wrong argument or environment variable is refused before anything is contacted, the arguments of a single request included: it raises `TypeError`, `ValueError` or `OverflowError` instead, and for a variable it is `AdbVariableError`, with the name in `variable`. That covers the addresses, ports, variables and adb path, the serial of `select_device()` and of a device object, a command or serial that is too long for the adb protocol or cannot be written as UTF-8, the `data` and `mtime` of `push`, and every timeout: one that is not a number is a `TypeError`, a negative one or NaN a `ValueError`, and an infinite one or one too large for the system an `OverflowError`. A negative `timeout` of `open_exec` is not refused: its time is simply over. `AdbClient(timeout=...)` is checked at each request, not when the client is made. Checking an unusual timeout (anything but a plain `int` or `float` from 0 to 1,000,000 seconds) needs a socket; when none can be made, the request raises `AdbServerUnavailableError` and nothing is sent. The `serial` and `command` of the `AdbClient` methods are not checked for type: a value that is not a `str` is written into the request as Python formats it, so `b"true"` is sent as the text `b'true'`.

## Development

```sh
uv sync --locked
uv run ruff check .
uv run ruff format --check .
uv run ty check
uv run pytest
```

The tests need no device and no adb: they talk to a fake adb server on a loopback port, and a guard fails any test that reaches another address or starts a program it does not expect.

## Contributing

Issues are welcome. Report a suspected vulnerability privately instead, as [SECURITY.md](SECURITY.md) describes. While adbwire is alpha, pull requests are not accepted yet.

## License

MIT. See [LICENSE](LICENSE).
