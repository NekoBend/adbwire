# adbwire

[![ci](https://github.com/NekoBend/adbwire/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/NekoBend/adbwire/actions/workflows/ci.yml) [![license](https://img.shields.io/badge/license-MIT-blue)](LICENSE) [![python](https://img.shields.io/badge/python-3.12%2B-blue)](#requirements)

adbwire is a small Python client for the adb server, the background process of the Android Debug Bridge that talks to devices and emulators. It speaks the adb server's protocol over one TCP connection per request: it lists the devices, chooses one, runs commands on it with the `shell:` and `exec:` services, and pushes files with the sync service.

adbwire is the adb layer of [uiprobe](https://github.com/NekoBend/uiprobe) and the tools built with it. It has no command of its own.

## Status

adbwire is alpha software: the Python API may change in any later version. This is a development snapshot, version 0.1.0a1.dev0; no alpha is tagged yet. [CHANGELOG.md](CHANGELOG.md) lists what changes.

## What it does and does not do

- adbwire sends no input of its own. It never taps, swipes, presses keys or types text on a device; it runs only the commands and files its caller passes to it, and the reads it needs to list, describe, choose and prove a device (the device list, a few properties such as the API level, the serial number and the build fingerprint, and the kernel's boot id).
- A device object can be pinned (`pin=True` or `pin_transport()`). Pinning reads the device's identity: emulator or not, serial number, build fingerprint and the kernel's boot id. From then on the object sends its requests to the transport number on which it proved that identity, and before each one it checks in the server's device list that the number still belongs to the same serial. Use a device object for one request at a time: what is said here about the pin holds only when no two requests through the same object overlap, for example from two threads. When requests overlap, one can be sent without a fresh proof after another fails, either during the proof or between the last check and the write. An earlier proof can also overwrite a later move of the pin, leaving it on an old transport number. A request that found the object not yet pinned can still go by serial after the pin was made.
- After a request through the pin failed, or when that check finds the number missing or offline, the object sends nothing but the identity read to any device until that read has returned the pinned identity again. The read goes to the transport then listed for the serial, so it can reach a replacement. A shell request that is not marked read-only does not start this read. It is refused, usually with `details["reason"]` equal to `pin_not_proven`, and a later read-only request may prove the device again. When a tool sends a request that changes the device through the private `_call` with `strict=False`, the device is proven first, and the request is sent only after that. When the proof fails, or the device had no readable boot id to prove it by, the pin ends and the object refuses every later request.
- A serial that the server sent and that is not valid UTF-8 is shown with U+FFFD, and `serial_exact` of its `DeviceInfo` is `False`. A request by such a text does not reach that device, and can reach another one whose real serial looks the same, for which `serial_exact` is `True`. So `select_device()` and device objects refuse such a device, and `device_details()` lists it without asking it anything. With `AdbClient` you can still send to it: use its `transport_id` when it has one; without one, send it nothing. A plain space or a line feed in a serial cannot be told from the end of the serial or of its line, so such a serial is not read whole, and `serial_exact` does not show it. White space of other kinds is kept.
- The pin has three limits. A replacement that presents the same identity values, boot id included, cannot be told apart from the original. A device that took over both the serial and the number goes unnoticed as long as no request failed and no check found the number missing or offline. A swap in the instant between the check and the request goes unnoticed too. Without a pin, requests go by serial.
- adbwire has no public device class to create directly. The classes behind a device object, with `pin=True` and `pin_transport()`, are private base classes, on which the tools built on adbwire define their own device classes.
- It connects only to the adb server, which is on `127.0.0.1:5037` unless you choose another address, following adb's order. An `adb_server` argument is the whole address, written `tcp:HOST:PORT`, for example `tcp:127.0.0.1:5037` or, with an IPv6 address in brackets, `tcp:[::1]:5037`. So is a non-empty `ADB_SERVER_SOCKET` when there is no argument; the variables below are then not read, so a malformed one among them is ignored. Otherwise `ANDROID_ADB_SERVER_ADDRESS` (the host) and `ANDROID_ADB_SERVER_PORT` (the port) form one address together, and a missing or empty one takes its default, `127.0.0.1` or `5037`. A malformed port raises `AdbVariableError` even when the host is valid. A form adbwire does not support (a host name, `tcp:PORT` without a host, `unix:`) is an error, never ignored. `AdbClient` itself does not choose its address from the variables; `resolve_server_address()`, `devices()`, `device_details()` and device objects do. When an `AdbClient` decides whether it may start the server, it still treats a non-empty `ANDROID_ADB_SERVER_ADDRESS` as a chosen address, whatever endpoint the client was given. A `ServerAddress` that you make yourself counts as a chosen address, also for `127.0.0.1` and `5037`; only with `is_default=True` and exactly that host and port does it count as the default, for which a client may start the server. adbwire opens no other network connection and makes no DNS lookup itself (Windows can do both when adb is looked for in a network folder, see below): the host must be an IP address or `localhost`, which means `127.0.0.1` without a lookup.
- When it cannot connect, no address was chosen (passing `tcp:127.0.0.1:5037` counts as choosing it), starting was not turned off (`start_server=False`) and adb was found, it runs `adb start-server`, at most once per client object as long as its requests do not overlap; two at the same moment, from two threads, can each run it. A device object that is used for one request at a time never starts a server once it has begun pinning. The device listing made when the object is created comes before that, so it can start the server, also with `pin=True`. The call has a fixed argument list, an empty standard input and never goes through a shell. That server gets `ADB_MDNS=0`, so it sends no mDNS queries to the local network, and none of the variables that choose a server address; the rest of the environment is passed on unchanged. It keeps running afterwards, like any adb server. What `adb start-server` prints is kept in memory while it runs, without a limit on its size. It is given 30 seconds. When it ends with 0, adbwire looks for the server for 5 more, where a single look can take the client's timeout; after another exit status it looks once more, and not at all when adb did not end in time. When a process that adb left behind keeps the output open until the time is over, adb counts as one that did not end in time, also when it has ended itself. The `start_timeout` of `AdbClient`, more than 0 and at most 3600 seconds, sets one limit for adb and the looks together. Creating and stopping the process of adb can make it take longer than that, and leaves less time for the looks; on Windows it can take much longer when a process that adb left behind keeps the output open. When no server comes up, `details` of the error has the exit status (`start_exit_status`), if adb ended and its output was read before the time was over, and the first 200 characters of what it printed (`start_output`), if anything; they are not in the message. `start_output_limit` changes that length, which is counted before unusual characters are escaped.
- adbwire looks for adb in this order: its argument, the calling tool's own variable when the tool names one, `ADBWIRE_ADB`, `adb` on `PATH`, then `platform-tools/adb` under `ANDROID_HOME` and `ANDROID_SDK_ROOT`. An argument or a variable holds a path, or a name without a folder (`adb`) that is searched on `PATH`. An adb named by the argument or a variable that is missing, not executable or, on Windows, not an `.exe` file is a `ValueError`, and the search does not go on to the next source. On `PATH` and in the SDK folders such a file is skipped. An empty variable counts as unset. `AdbClient` takes `adb_path` only as an absolute path, and on Windows only as an `.exe` file; what `find_adb()` returns always qualifies. The adb that is found runs with the rights of your program, and adbwire does not check who made it: let only trusted folders and files stand in these places. On Windows a network path such as `\\server\share` is an absolute path too. When one stands in these places, looking for adb there makes Windows look up and contact that server, before adbwire connects to the adb server and also when that already runs.
- adb is looked for only when the server may be started, or when the argument is given. On Windows the name `adb` means `adb.exe`. `Path("./adb")` is the bare name, because pathlib drops the `./`, so pass the string `"./adb"`, on Windows `"./adb.exe"`, for a file in the current folder. The current folder is never searched implicitly; empty and relative `PATH` entries are ignored, and so are relative SDK folders. Quotes around a `PATH` entry are removed on Windows only.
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

Failures passed to the caller raise a subclass of `adbwire.errors.AdbwireError`, whose `code` is a fixed string such as `device_not_found` or `adb_server_unavailable`. Reads of optional properties for `device_details()` can fail without failing the listing; the value is then `None`.

A timeout of `shell`, `exec_out` or `push` is the longest silence allowed while an answer is read, so the output of a command can take longer as long as some of it keeps coming. For `open_exec` it is the time for one line. The answers that adbwire reads for itself are short, and for these the client's timeout (10 seconds unless you choose another) is the limit for the whole answer: the server's version, the device list, the properties for `device_details()` and the identity of a device. A property or an identity over 64 KiB counts as unreadable.

A malformed address, or an `adb` argument that names no usable file, is a `ValueError` and not an `AdbwireError`. When adbwire read the value from an environment variable, the error is `AdbVariableError`, a `ValueError` with the variable's name in `variable`.

adbwire is a low-level client and checks arguments only partly, so pass the documented types and ranges.

- The requests of `AdbClient` take a command and a serial only as a `str`, also beside a `transport_id`; anything else is a `TypeError` before the server is contacted. A serial that is a number has to be passed as text. Its `start_server` must be a `bool`, or making the client is a `TypeError`.
- An `AdbClient` request does not connect when its command, or the serial that it selects the device by, is too long for the adb protocol or cannot be written as UTF-8, or when its `transport_id` is neither an `int` nor `None`.
- `push` takes the content of a file only as `bytes`, `bytearray` or `memoryview`, and its path only as a `str`. Anything else, another buffer such as `array("B")` or an `mmap` included (a `memoryview` of it is taken), is a `TypeError` before the server is contacted.
- `ServerAddress` takes a `str` as its host and an `int` from 1 to 65535, but no `bool`, as its port. A wrong type is a `TypeError`, a port out of range a `ValueError`, when the address is made.
- Making a device object checks the types of `serial`, `start_server` and `pin`, the address and the `adb` argument before it contacts the server.
- A pinned device object checks its pin before each request, so there a wrong argument can surface after contact with the server or the device.

Other wrong values are not refused. For example, `push` takes `mtime` modulo 2**32, so `-1` is sent as 4294967295.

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
