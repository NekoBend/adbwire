# Changelog

All notable changes to adbwire are listed here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[PEP 440](https://peps.python.org/pep-0440/). While adbwire is in alpha, any
release may change the API.

## [Unreleased]

What the first alpha, 0.1.0a1, will hold. The [README](README.md) states the
rules and the limits of each point; the entries here only name them.

### Added

- `adbwire.adb.AdbClient`: a client for the adb server that needs nothing but
  the standard library. It is made with a `ServerAddress`, such as
  `resolve_server_address()` returns. `server_version` and `devices` ask the
  server, `shell` and `exec_out` run a command and return its output, and `push`
  writes a file to the device. `open_exec` returns an `ExecStream` with `send`
  and `read_line`, which a `with` statement closes. A timeout is a limit for
  silence or for a whole answer, depending on the request.
- The start of the adb server with `adb start-server`, when none answers, the
  client was given an adb program and the default address, and `start_server` is
  true. `start_timeout` is one time budget for adb and the attempts to connect
  after it; stopping adb can take longer. When no server comes up, the details of
  the error have `start_exit_status` and `start_output`, as far as they are
  known; `start_output_limit` sets how much of the output is kept.
- `adbwire.adb.resolve_server_address` and `adbwire.adb.find_adb`: the address
  of the server and the adb program, from an argument, the environment or the SDK
  folders. A tool can name a variable of its own for adb (`tool_variable`), which
  comes before `ADBWIRE_ADB`. A search skips relative folders; a relative path
  that names the file itself is taken.
- `adbwire.select.devices` and `select_device`: list the devices and choose one,
  by its serial, by `ANDROID_SERIAL`, or because it is the only one that is
  ready. `device_details` returns a `DeviceDetails` for each, with `api_level` and
  `emulator`, which are `None` when they could not be read.
- `adbwire.adb.DeviceInfo.serial_exact`: false when the server sent a serial that
  is not valid UTF-8. `select_device` and device objects refuse such a device,
  because a request by the shown text could reach another one. `AdbClient` can
  reach it by its `transport_id`, when it has one.
- A pin for the device objects of the tools built on adbwire (`pin=True` or
  `pin_transport()`). It reads the identity of the device and checks before each
  request that the server still lists the device under the same number. It can
  follow the device to another number after proving the identity again. Some
  replacements cannot be noticed; the README lists these cases.
- `adbwire.errors`: `AdbwireError`, the base class of the errors, with a fixed
  `code` and `details`. Its messages show text of the adb server or a device
  escaped. `AdbVariableError`, a `ValueError`, names the environment variable
  whose value cannot be used.
- Type annotations for the whole package (`py.typed`). Python 3.12 or newer is
  needed; the tests run on Linux and Windows with Python 3.12, 3.13 and 3.14.
