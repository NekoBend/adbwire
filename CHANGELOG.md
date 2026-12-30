# Changelog

All notable changes to adbwire are listed here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[PEP 440](https://peps.python.org/pep-0440/). While adbwire is in alpha, any
release may change the API.

## [Unreleased]

What the first alpha, 0.1.0a1, will hold. The pages under
[docs](docs) state the rules and the limits of each point; the entries here only
name them.

### Added

- `adbwire.adb.AdbClient`: a client for the server of adb, the Android Debug
  Bridge, that needs nothing but the standard library. It is made with a `ServerAddress`, such as
  `resolve_server_address()` returns. `server_version` and `devices` ask the
  server, `shell` and `exec_out` run a command and return its output, and `push`
  writes a file to the device. `open_exec` returns an `ExecStream` with `send`
  and `read_line`, which a `with` statement closes. A timeout is a limit for
  silence or for a whole answer, depending on the request.
- The start of the adb server: after a failed connection the client can run
  `adb start-server`, once, under the rules in
  [docs/connecting.md](docs/connecting.md#starting-the-adb-server).
  `start_timeout` is one time budget for adb and the attempts to connect after
  it; creating and stopping the process of adb can take longer. When no server
  comes up, the details of the error have `start_exit_status` and
  `start_output`, as far as they are known; `start_output_limit` is the length
  of that excerpt.
- `adbwire.adb.resolve_server_address`: the address of the server, from an
  argument, the variables that adb reads, or the default.
- `adbwire.adb.find_adb`: the adb program, from an argument, a variable of the
  tool's own (`tool_variable`), `ADBWIRE_ADB`, `PATH` or the SDK folders. A
  search skips relative folders; a relative path that names the file itself is
  taken.
- `adbwire.select.devices` and `select_device`: list the devices and choose one,
  by its serial, by `ANDROID_SERIAL`, or because it is the only one that is
  ready. `device_details` returns a `DeviceDetails` for each, with `api_level` and
  `emulator`, which are `None` when they could not be read.
- `adbwire.adb.DeviceInfo.serial_exact`: false when the server sent a serial that
  is not valid UTF-8. `select_device` and device objects refuse such a device,
  because a request by the shown text could reach another one. `AdbClient` can
  reach it by its `transport_id`, when it has one.
- A pin for the device objects of the tools built on adbwire (`pin=True` or
  `pin_transport()`). It reads the identity of the device. While the object is
  used for one request at a time, it checks before each one that the server still
  lists the serial under the pinned number. It can follow the device to another
  number after proving the identity again. Some replacements cannot be noticed;
  [docs/pinning.md](docs/pinning.md#what-a-pin-cannot-notice) lists these cases.
- `adbwire.errors`: `AdbwireError`, the base class for failures of the server and
  of devices, with a fixed `code` and `details`. Its messages show text of the adb server or a device
  escaped. `AdbVariableError`, a `ValueError`, names the environment variable
  whose value cannot be used.
- Type annotations for the whole package (`py.typed`). Python 3.12 or newer is
  needed; the tests run on Linux and Windows with Python 3.12, 3.13 and 3.14.
