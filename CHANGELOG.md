# Changelog

All notable changes to adbwire are listed here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[PEP 440](https://peps.python.org/pep-0440/). While adbwire is in alpha, any
release may change the API.

## [Unreleased]

## [0.1.0a1] - 2026-12-31

The first alpha. The pages under [docs](docs) state the rules and the limits.

### Added

- `AdbClient`: the server's version, the device list, `shell`, `exec_out`,
  `open_exec` and `push`.
- `devices`, `select_device` and `device_details`: list the devices, choose one,
  and read its API level and whether it is an emulator
  ([devices.md](docs/devices.md)).
- `resolve_server_address` and `find_adb`: the address of the server and the adb
  program, from an argument, the environment, `PATH` or the SDK folders
  ([connecting.md](docs/connecting.md)).
- The start of the adb server when none answers at the default address, with
  `start_timeout` and `start_output_limit`
  ([the conditions](docs/connecting.md#starting-the-adb-server)).
- `DeviceInfo.serial_exact`, false for a serial that is not valid UTF-8. Such a
  device is listed but not chosen
  ([why](docs/devices.md#serials-that-cannot-be-trusted)).
- A pin that keeps the device objects of the tools built on adbwire on one device,
  within [its limits](docs/pinning.md#what-a-pin-cannot-notice).
- Errors with a fixed `code` and `details`
  ([the codes](docs/requests.md#errors)).
- Type annotations for the whole package.

### Known limits

- Tried once with a real adb server (adb 37.0.1) and an Android 16 emulator. The
  tests use a fake server; physical devices and macOS are untested.
- A device can give a pushed file more rights than asked for
  ([details](docs/requests.md#the-rights-of-a-pushed-file)).

[Unreleased]: https://github.com/NekoBend/adbwire/compare/v0.1.0a1...main
[0.1.0a1]: https://github.com/NekoBend/adbwire/releases/tag/v0.1.0a1
