# Changelog

All notable changes to adbwire are listed here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[PEP 440](https://peps.python.org/pep-0440/). While adbwire is in alpha, any
release may change the API.

## [Unreleased]

What the first alpha will hold. The README describes each point, its rules and
its limits.

### Added

- `adbwire.adb.AdbClient`: a client for the adb server that needs nothing but
  the standard library. It reads the server's version and the device list, runs
  commands with the `shell:` and `exec:` services (`shell`, `exec_out`), keeps a
  command open for input and output (`open_exec`), and writes a file to the
  device (`push`). Every wait has a limit.
- The start of the adb server when none runs, no address was chosen and
  `start_server` is true. `start_timeout` limits the whole start, and the
  details of the error show the exit status and the first output of adb, up to
  `start_output_limit` characters.
- `adbwire.adb.resolve_server_address` and `adbwire.adb.find_adb`: the address
  of the server and the adb program, chosen from an argument, the variables that
  adb reads and `ADBWIRE_ADB`, `PATH`, or the SDK folders. Relative folders and
  the current folder are never searched for adb.
- `adbwire.select`: `devices`, `select_device` and `device_details` list the
  devices, choose one by its serial or `ANDROID_SERIAL`, and read the API level
  and whether it is an emulator.
- A pin for the device objects of the tools built on adbwire: requests stay on
  the device whose identity was read first, also when the adb server gives it
  another number, and stop when it cannot be proven again.
- `DeviceInfo.serial_exact`: false for a serial that is not valid UTF-8. Such a
  device is listed but never chosen, because a request by the shown text could
  reach another one.
- `adbwire.errors`: the errors, each with a fixed `code` and `details`. Text of
  the adb server or a device is escaped in their messages.
- Type annotations for the whole package (`py.typed`), and support for Python
  3.12 to 3.14 on Linux and Windows.
