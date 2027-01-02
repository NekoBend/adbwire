# Changelog

All notable changes to adbwire are listed here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[PEP 440](https://peps.python.org/pep-0440/). While adbwire is in alpha, any
release may change the API.

## [Unreleased]

## [0.1.0a3] - 2027-01-02

Two modules with the rules of adb's protocol, for code that talks to the adb server
in its own way, and a more exact reading of what the server answers.

### Added

- `adbwire.wire`: the rules of the adb server's protocol without a connection, for
  code that talks to the server in its own way ([protocol.md](docs/protocol.md)).
- `adbwire.shellv2`: reads the output, the errors and the exit status of a command
  apart from each other, also without a connection
  ([protocol.md](docs/protocol.md#output-errors-and-exit-status)).

### Changed

- What the adb server says when it cannot give a device is read from how its text
  begins. Another refusal that holds "not found", "offline" or "unauthorized" somewhere
  no longer reads as a missing, offline or unauthorized device
  ([protocol.md](docs/protocol.md#errors)).
- The error of a request that is too long names its length and the limit.

### Fixed

- A line of the device list that begins with a space, or with `(no serial number)` and
  no space behind it, is skipped, and only plain spaces separate the state and the
  values. Before, such a device could seem to have another serial, or to be ready. No
  adb is known to print such lines.

## [0.1.0a2] - 2026-12-31

Two parsers for code that talks to the adb server in its own way. Nothing that
existed before changes.

### Added

- `parse_devices`: the parser of the device list, for code that asks the adb server
  in its own way ([devices.md](docs/devices.md#a-list-that-you-fetched-yourself)).
- `parse_identity`: reads what `IDENTITY_COMMAND` printed, for code that compares a
  device before and after a reconnect
  ([pinning.md](docs/pinning.md#comparing-devices-yourself)).

## [0.1.0a1] - 2026-12-31

The first alpha. The pages under [docs](docs) state the rules and the limits.

### Added

- `AdbClient`: the server's version, the device list, `shell`, `exec_out`,
  `open_exec` and `push`.
- `devices` and `select_device`: list the devices and choose one. `device_details`
  lists them with API level and emulator or not, where that could be read
  ([devices.md](docs/devices.md)).
- `resolve_server_address`: the address of the server, from an argument or the
  environment. `find_adb`: the adb program, also from `PATH` or the SDK folders
  ([connecting.md](docs/connecting.md)).
- The start of the adb server when none answers at the default address, with
  `start_timeout` and `start_output_limit`
  ([the conditions](docs/connecting.md#starting-the-adb-server)).
- `DeviceInfo.serial_exact`, false for a serial that is not valid UTF-8. Such a
  device is listed but not chosen
  ([why](docs/devices.md#serials-that-cannot-be-trusted)).
- A pin that keeps the device objects of the tools built on adbwire on one device,
  within [its limits](docs/pinning.md#what-a-pin-cannot-notice).
- `AdbwireError` and its subclasses, each with a fixed `code`, and `details`
  ([the codes](docs/requests.md#errors)).
- Type annotations for the whole package.

### Known limits

- Tried once with a real adb server (adb 37.0.1) and an Android 16 emulator. The
  tests use a fake server; physical devices and macOS are untested.
- A device can give a pushed file more rights than asked for
  ([details](docs/requests.md#the-rights-of-a-pushed-file)).

[Unreleased]: https://github.com/NekoBend/adbwire/compare/v0.1.0a3...main
[0.1.0a3]: https://github.com/NekoBend/adbwire/releases/tag/v0.1.0a3
[0.1.0a2]: https://github.com/NekoBend/adbwire/releases/tag/v0.1.0a2
[0.1.0a1]: https://github.com/NekoBend/adbwire/releases/tag/v0.1.0a1
