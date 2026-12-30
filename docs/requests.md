# Requests, time limits and errors

- [What adbwire sends on its own](#what-adbwire-sends-on-its-own)
- [Time limits](#time-limits)
- [The rights of a pushed file](#the-rights-of-a-pushed-file)
- [Errors](#errors)
- [What is checked before a request](#what-is-checked-before-a-request)

## What adbwire sends on its own

adbwire sends no input of its own: it never taps, swipes, presses keys or types
text on a device. It runs only the commands and files that its caller passes to
it, and the reads that it needs to list, describe, choose and prove a device:

- the device list;
- a few properties, such as the API level, the serial number and the build
  fingerprint;
- the kernel's boot id.

It opens one TCP connection to the adb server for each request:

| Method | Service of the adb server |
| --- | --- |
| `shell` | `shell:` |
| `exec_out`, `open_exec` | `exec:` |
| `push` | `sync:` |

## Time limits

| Request | What the timeout limits |
| --- | --- |
| `shell`, `exec_out`, `push` | the longest silence while an answer is read; a command that keeps printing can take longer |
| `open_exec` | the time for one line |
| what adbwire reads for itself: the server's version, the device list, the properties for `device_details()`, the identity of a device | the whole answer, by the client's timeout |

A `push` has to send its whole content within the client's timeout, also when the
data keeps moving. For a large file give `AdbClient` a longer `timeout`.

The client's timeout is 10 seconds unless you choose another. A property or an
identity over 64 KiB counts as unreadable.

The start of the adb server has
[limits of its own](connecting.md#how-long-it-can-take).

## The rights of a pushed file

`push` asks for a regular file that only its owner can read and write:
`mode=0o100600`, the type of the file and the rights 0600. **The device decides, and
can give more:** an Android 16 emulator gave the rights 0666, so everybody who
reaches the file could read and change it.

- Put no secret into a pushed file.
- Do not trust a file, such as a script to run, that lay where others can write to
  it. Push it into a folder that only you can enter.
- `chmod 600` after the push is no full answer: others can have opened or changed the
  file before. `shell()` does not return the exit status of a command, so look at the
  rights afterwards, for example with `stat`.

## Errors

A failure of the adb server or of a device that is passed to the caller raises a
subclass of `adbwire.errors.AdbwireError`.
Its `code` is a fixed string to test for:

| `code` | Class |
| --- | --- |
| `adb_server_unavailable` | `AdbServerUnavailableError` |
| `device_not_found` | `DeviceNotFoundError` |
| `multiple_devices` | `MultipleDevicesError` |
| `device_offline` | `DeviceOfflineError` |
| `device_unauthorized` | `DeviceUnauthorizedError` |
| `adb_error` | `AdbError` |
| `input_failed` | `InputFailedError`, for the tools built on adbwire |

These wrong values are not an `AdbwireError`:

- A malformed address, or an `adb` argument that names no usable file, is a
  `ValueError`.
- When adbwire read such an address or adb from an environment variable, the error
  is `AdbVariableError`: a `ValueError` with the variable's name in `variable`.
- A wrong type is a `TypeError` where the next section says so.

## What is checked before a request

adbwire is a low-level client and checks arguments only partly, so pass the
documented types and ranges.

| Where | What is checked | Error |
| --- | --- | --- |
| requests of `AdbClient` | command and serial are a `str`, also beside a `transport_id`; pass a serial that is a number as text | `TypeError` |
| `AdbClient(...)` | `start_server` is a `bool` | `TypeError` |
| `push` | the path is a `str`; the content is `bytes`, `bytearray` or `memoryview` | `TypeError` |
| `ServerAddress(...)` | the host is a `str`, the port an `int` and no `bool` | `TypeError` |
| `ServerAddress(...)` | the port is 1 to 65535 | `ValueError` |

- These checks come before the server is contacted.
- `push` refuses every other buffer, such as `array("B")` or an `mmap`. A
  `memoryview` of it is taken.
- A request of `AdbClient` does not connect when its command, or the serial that
  it selects the device by, is too long for the adb protocol or cannot be written
  as UTF-8, or when its `transport_id` is neither an `int` nor `None`.
- Making a device object checks the types of `serial`, `start_server` and `pin`,
  the address and the `adb` argument before it contacts the server.
- A pinned device object checks its pin before each request. There a wrong
  argument can surface after contact with the server or the device.

The path of a `push` has to begin with `/`, to have no comma, line feed or NUL, and
to be at most 1000 bytes long as UTF-8. Another one is a `ValueError`.

**Some other wrong values are not refused.** For example, `push` takes `mtime` modulo
2**32, so `-1` is sent as 4294967295.
