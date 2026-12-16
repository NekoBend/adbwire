# adbwire

[![ci](https://github.com/NekoBend/adbwire/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/NekoBend/adbwire/actions/workflows/ci.yml) [![license](https://img.shields.io/badge/license-MIT-blue)](LICENSE) [![python](https://img.shields.io/badge/python-3.12%2B-blue)](#requirements)

adbwire is a small Python client for the adb server, the background process of the Android Debug Bridge that talks to devices and emulators. It speaks the adb server's protocol over one TCP connection per request: it lists the devices, chooses one, runs commands on it with the `shell:` and `exec:` services, and pushes files with the sync service. Its pin keeps the requests of a device object on the device it proved by its identity (its serial, build fingerprint and boot id); the docstring of `adbwire.pin` says what that catches and what it does not.

adbwire is the adb layer of [uiprobe](https://github.com/NekoBend/uiprobe) and the tools built with it. It has no command of its own.

## Status

adbwire is alpha software: the Python API may change in any later version. This is a development snapshot, version 0.1.0a1.dev0; no alpha is tagged yet.

## What it does and does not do

- adbwire sends no input of its own. It never taps, swipes, presses keys or types text on a device; it runs only the commands its caller passes to it, and the reads it needs to choose and prove a device (the device list, and properties such as the serial, the build fingerprint and the boot id).
- It connects only to the adb server, which is on `127.0.0.1:5037` unless you choose another address with an argument or with `ADB_SERVER_SOCKET`, `ANDROID_ADB_SERVER_ADDRESS` or `ANDROID_ADB_SERVER_PORT`, read as adb reads them. It makes no other network connection and no DNS lookup: the host must be an IP address or `localhost`, which means `127.0.0.1` without a lookup.
- When the server is not running and no address was chosen, it runs `adb start-server` once, with a fixed argument list, an empty standard input and never through a shell. That server gets `ADB_MDNS=0`, so it sends no mDNS queries to the local network, and none of the variables that choose a server address. It keeps running afterwards, like any adb server.
- adbwire looks for adb in this order: its argument, the calling tool's own variable when the tool names one, `ADBWIRE_ADB`, `adb` on `PATH`, then `platform-tools/adb` under `ANDROID_HOME` and `ANDROID_SDK_ROOT`. An argument or a variable holds a path, or a name without a folder (`adb`) that is searched on `PATH` and never in the current folder (write `./adb` for a file there). Relative and empty `PATH` entries and relative SDK folders are not used, the file must be executable, and on Windows only an `.exe` file is accepted.
- It uses only the Python standard library.

## Requirements

- Python 3.12 or newer.
- `adb` from the Android SDK Platform-Tools, and a device or emulator that adb can see.
- No Python dependencies.

CI tests adbwire on Linux and Windows with Python 3.12, 3.13 and 3.14. macOS is not tested in CI yet.

## Installation

From the GitHub repository:

```sh
pip install git+https://github.com/NekoBend/adbwire.git
```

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

Every failure that involves the device or the adb server raises a subclass of `adbwire.errors.AdbwireError`, whose `code` is a fixed string such as `device_not_found` or `adb_server_unavailable`.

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
