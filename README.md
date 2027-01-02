# adbwire

[![ci](https://github.com/NekoBend/adbwire/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/NekoBend/adbwire/actions/workflows/ci.yml) [![license](https://img.shields.io/badge/license-MIT-blue)](LICENSE) [![python](https://img.shields.io/badge/python-3.12%2B-blue)](#requirements)

Talk to the adb server (Android Debug Bridge) from Python: list devices, run
commands, push files.

With an adb server running, one device ready that has a serial number, and
`ANDROID_SERIAL` not set, the model name of that device:

```python
from adbwire.adb import AdbClient, resolve_server_address
from adbwire.select import select_device

client = AdbClient(resolve_server_address())
device = select_device(client.devices())
print(client.shell(device.serial, "getprop ro.product.model").decode())
```

- **Light:** only the Python standard library. The two imports above took about
  20 ms.
- **Direct:** it speaks the adb server's protocol, one TCP connection per
  request, and runs the `adb` program only to start the server.
- **Quiet:** it never taps, swipes, presses keys or types text by itself.

The time is the median of 40 starts on one Linux machine with Python 3.14, late
in 2026.

**Status: alpha.** The API may change in any later version. This is
version 0.1.0a3.

## Installation

adbwire is not published on PyPI. Install the latest alpha from GitHub (git is needed):

```sh
pip install "git+https://github.com/NekoBend/adbwire.git@v0.1.0a3"
```

Without `@v0.1.0a3` you get the newest state instead.

[uiprobe](https://github.com/NekoBend/uiprobe) and the tools built with it use
adbwire. Before its commit 00e347c of 2026-12-30 uiprobe contained a copy: do not
install such a state beside adbwire, because both claim the same files.

## What it can do

| You want to | Use | More |
| --- | --- | --- |
| list the devices, in every state | `devices()` | [devices.md](docs/devices.md) |
| choose one | `select_device()` | [devices.md](docs/devices.md#choosing-a-device) |
| learn API level and emulator or not | `device_details()` | [devices.md](docs/devices.md#api-level-and-emulator) |
| run a command and get its output | `AdbClient.shell()` | [requests.md](docs/requests.md) |
| get output byte for byte | `AdbClient.exec_out()` | [requests.md](docs/requests.md) |
| talk to a command while it runs | `AdbClient.open_exec()` | [requests.md](docs/requests.md) |
| write a file to the device | `AdbClient.push()` | [requests.md](docs/requests.md#what-is-checked-before-a-request) |
| find the server's address and adb | `resolve_server_address()`, `find_adb()` | [connecting.md](docs/connecting.md) |
| talk to the adb server in your own way | `adbwire.wire`, `adbwire.shellv2` | [protocol.md](docs/protocol.md) |
| build a tool that stays on one device | a pinned device object | [pinning.md](docs/pinning.md) |

adbwire has no command of its own.

## Examples

List the devices, starting the adb server
[if that is allowed](docs/connecting.md#starting-the-adb-server) and none runs:

```python
from adbwire.select import devices

for info in devices():
    print(info.serial, info.state, info.model)
```

Push a file, replacing one that is there, then read it back (`client` and
`device` as at the top):

```python
client.push(device.serial, "/data/local/tmp/adbwire-example.txt", b"hello\n")
print(client.exec_out(device.serial, "cat /data/local/tmp/adbwire-example.txt"))
```

Tell one failure from another, here with a serial that may be absent (`client` as
at the top):

```python
from adbwire.errors import AdbwireError

try:
    client.shell("emulator-5554", "true")
except AdbwireError as error:
    print(error.code)  # for example device_not_found
```

## Good to know

- **adbwire may run `adb start-server`** when no server answers at the default
  address. `start_server=False` prevents it
  ([the conditions](docs/connecting.md#starting-the-adb-server)).
- **The adb that it finds runs with your program's rights.** Let only trusted
  files stand where it [looks](docs/connecting.md#how-adb-is-found). On Windows
  that search can contact a network folder.
- **A timeout is not a limit for a whole command.** For `shell`, `exec_out` and
  `push` it is the longest silence while an answer is read ([time limits](docs/requests.md#time-limits)).
- **A pushed file is not private.** The device can let others read and change it
  ([its rights](docs/requests.md#the-rights-of-a-pushed-file)).
- **Not every wrong argument is refused.** Pass the documented types and ranges
  ([what is checked](docs/requests.md#what-is-checked-before-a-request)).
- **By default requests go by serial**, also to another device that has taken over
  that serial. A [pin](docs/pinning.md) goes by the transport number and notices
  some replacements, not all.
- **Use a pinned device object for one request at a time.** Even then some
  replacements of a device go unnoticed
  ([the limits](docs/pinning.md#what-a-pin-cannot-notice)).
- **Two devices can look the same.** A serial that is not valid UTF-8 has
  `serial_exact` false, and such a device is not chosen
  ([why](docs/devices.md#serials-that-cannot-be-trusted)).
- **On its own it only reads** what it needs to list, describe, choose and prove a
  device ([the reads](docs/requests.md#what-adbwire-sends-on-its-own)).

## Requirements

- Python 3.12 or newer, and no other Python package. CI tests Linux and
  Windows with Python 3.12 to 3.15, not macOS. The free-threaded builds 3.14t and
  3.15t are tried there, but not promised.
- An adb server that sees a device or an emulator. Tried once with adb 37.0.1 and
  an Android 16 emulator; the tests use a fake server. Physical devices are
  untested.
- `adb` from the Android SDK Platform-Tools, only to start that server.

## Documentation

| Page | About |
| --- | --- |
| [connecting.md](docs/connecting.md) | the server's address, starting it, finding adb |
| [devices.md](docs/devices.md) | listing and choosing devices, serials |
| [requests.md](docs/requests.md) | time limits, pushed files, errors, checks of arguments |
| [pinning.md](docs/pinning.md) | keeping a device object on one device |
| [protocol.md](docs/protocol.md) | talking to the adb server in your own way |
| [CHANGELOG.md](CHANGELOG.md) | what changes |

## Questions and contributions

- Bugs and questions: [GitHub issues](https://github.com/NekoBend/adbwire/issues)
- Security problems: privately, see [SECURITY.md](SECURITY.md)
- Pull requests are not accepted while adbwire is alpha.

## Development

With [uv](https://docs.astral.sh/uv/), from the repository root:

```sh
uv sync --locked
uv run ruff check .
uv run ruff format --check .
uv run ty check
uv run pytest
```

No device and no adb is needed: the tests use a fake adb server on a loopback
port. A guard fails a test that reaches another address or starts a program it
does not expect.

## License

MIT. See [LICENSE](LICENSE).
