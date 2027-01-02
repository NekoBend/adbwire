# Talking to the adb server in your own way

`adbwire.wire` has the rules of the adb server's protocol, for code with a
connection of its own, for example with asyncio. Nothing in it opens a connection
or waits. `AdbClient` follows the same rules.

- [An example](#an-example)
- [What is there](#what-is-there)
- [Errors](#errors)
- [What is not checked](#what-is-not-checked)

## An example

The device list, with a plain socket and an adb server at its default address:

```python
import socket

from adbwire.adb import parse_devices
from adbwire.wire import (
    DEVICES_REQUEST,
    encode_request,
    parse_length,
    parse_status,
    refusal,
)


def read_exact(answer, size):
    data = answer.read(size)
    if len(data) < size:
        raise EOFError("the connection ended early")
    return data


with (
    socket.create_connection(("127.0.0.1", 5037), timeout=10) as sock,
    sock.makefile("rb") as answer,
):
    sock.sendall(encode_request(DEVICES_REQUEST))
    okay = parse_status(read_exact(answer, 4))
    text = read_exact(answer, parse_length(read_exact(answer, 4)))

if not okay:
    raise refusal(DEVICES_REQUEST, text.decode("utf-8", "replace"))
for info in parse_devices(text):
    print(ascii(info.serial), ascii(info.state))
```

- A connection can end early. Without the check in `read_exact()` a cut list would read
  as a shorter one.
- A serial or a state can hold control characters, so the example escapes them.

## What is there

| Name | What it does |
| --- | --- |
| `encode_request()` | the bytes that send a request |
| `parse_status()` | `OKAY` is `True`, `FAIL` is `False` |
| `parse_length()` | the length in front of a text or an answer |
| `refusal()` | the error for the text of a `FAIL` |
| `DEVICES_REQUEST` | asks for the device list; `parse_devices()` reads the answer |
| `transport_request()` | selects the device for the next request on the connection |
| `features_request()`, `parse_features()` | ask for the features of a device, and read the answer |

The answers to `DEVICES_REQUEST` and `features_request()` have a length after `OKAY`.
After `transport_request()` nothing follows the `OKAY`.

## Errors

| Case | Error |
| --- | --- |
| a status that is neither `OKAY` nor `FAIL` | `AdbError`, `details["reason"]` is `"invalid_status"` |
| a length that is not four hexadecimal digits | `AdbError`, `details["reason"]` is `"invalid_length"` |
| a request over 65535 bytes, or one that cannot be written as UTF-8 | `ValueError` |
| a request, a serial (`None` is fine in `refusal()`) or the text for `refusal()` that is not a `str` | `TypeError` |

`refusal()` returns an error and does not raise it. With a serial it returns
`DeviceNotFoundError`, `DeviceOfflineError` or `DeviceUnauthorizedError` when the text
says so, else `AdbError`. The text is in `details["message"]`, unchanged.

adb has no code for the kind of a refusal. It is read from words such as "not found",
so an unusual text can give another kind than you expect. Pass the serial for a request
that selects or names a device, and leave it out for a service on a device that is
selected already: its "file not found" would read as a missing device.

## What is not checked

A serial goes into a request as it is, also when it is empty or holds control
characters. Take it from the device list, but not

- the text `(no serial number)`, which stands for a device without one;
- a serial whose `serial_exact` is
  [`False`](devices.md#serials-that-cannot-be-trusted).

The limit of 65535 bytes is checked by `encode_request()`, for the whole request.
