# Talking to the adb server in your own way

`adbwire.wire` has the rules of the adb server's protocol, for code with a
connection of its own, for example with asyncio. `adbwire.shellv2` reads what a
command sends with the shell protocol v2. Nothing in them opens a connection or
waits. `AdbClient` uses `adbwire.wire` itself, but not the shell protocol v2.

- [An example](#an-example)
- [What is there](#what-is-there)
- [Errors](#errors)
- [What is not checked](#what-is-not-checked)
- [Output, errors and exit status](#output-errors-and-exit-status)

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
| `MAX_REQUEST` | the longest request: 65535 bytes |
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
| a status that is neither `OKAY` nor `FAIL` | `AdbError`, `details["reason"]` is `"invalid_status"`, `details["raw"]` has the bytes in hexadecimal |
| a length that is not four hexadecimal digits | `AdbError`, `details["reason"]` is `"invalid_length"`, `details["raw"]` as above |
| a request over 65535 bytes, or one that cannot be written as UTF-8 | `ValueError` |
| a request, a serial (`None` is fine in `refusal()`) or the text for `refusal()` that is not a `str` | `TypeError` |

`refusal()` returns an error and does not raise it. With a serial it returns
`DeviceNotFoundError`, `DeviceOfflineError` or `DeviceUnauthorizedError` when the text
says so, else `AdbError`. The text is in `details["message"]`, unchanged.

adb has no code for the kind of a refusal. It is read from how the text begins. Upper
and lower case count as the same there, and several spaces behind the word `device` as
one:

| The text begins with | Error |
| --- | --- |
| `device '...' not found`, `device not found`, `no device` | `DeviceNotFoundError` |
| `device unauthorized` | `DeviceUnauthorizedError` |
| `device offline` | `DeviceOfflineError` |
| anything else, such as `device still authorizing` or `closed` | `AdbError` |

Pass the serial for a request that selects or names a device, and leave it out for a
service on a device that is selected already.

## What is not checked

A serial goes into a request as it is, also when it is empty or holds control
characters. Take it from the device list, but not

- the text `(no serial number)`, which stands for a device without one;
- a serial whose `serial_exact` is
  [`False`](devices.md#serials-that-cannot-be-trusted).

`MAX_REQUEST` is checked by `encode_request()`, for the whole request.

## Output, errors and exit status

`shell()` and `exec_out()` of `AdbClient` do not return the exit status of a command. The
shell protocol v2 does, and it keeps the error output apart. `adbwire.shellv2` reads it.

The device needs the feature `SHELL_V2`: look for it in what `parse_features()` returns.

With `read_exact()` from [the example above](#an-example) and a serial from the device
list:

```python
from adbwire.shellv2 import (
    CLOSE_STDIN,
    ShellV2Decoder,
    collect_events,
    shell_request,
)
from adbwire.wire import transport_request


def run(serial, command):
    decoder, partial, events, status = ShellV2Decoder(), bytearray(), [], None
    with (
        socket.create_connection(("127.0.0.1", 5037), timeout=10) as sock,
        sock.makefile("rb") as answer,
    ):
        for request, device in (
            (transport_request(serial), serial),
            (shell_request(command), None),
        ):
            sock.sendall(encode_request(request))
            if not parse_status(read_exact(answer, 4)):
                text = read_exact(answer, parse_length(read_exact(answer, 4)))
                raise refusal(request, text.decode("utf-8", "replace"), device)
        sock.sendall(CLOSE_STDIN)
        while status is None and (data := answer.read1(65536)):
            status, error = collect_events(decoder, data, partial, events)
            if status is None and error is not None:
                raise error
    return status, events
```

`events` is a list such as `[("stdout", b"..."), ("stderr", b"...")]`.

**A status of `None` means that it is not known.** The connection ended before the status
came. The command can have run to its end all the same, so do not repeat it blindly. The
example then leaves out the output of a packet that was cut: it is in `partial`, and
`decoder.receiving` says which output it is.

| Name | What it does |
| --- | --- |
| `SHELL_V2` | the feature that the device needs |
| `shell_request()` | runs a command, on a connection where the device is selected |
| `CLOSE_STDIN` | sent first, it closes the input of the command |
| `ShellV2Decoder` | `feed()` takes the bytes of one read, in any split; `receiving` names the output of which only a part has arrived |
| `collect_events()` | gives whole packets |
| `collect_parts()` | gives the output as it arrives |
| `ShellEvent` | the type of what the collectors give: `("stdout" or "stderr", bytes)` |
| `ShellPiece` | the type of what `feed()` gives: `("stdout" or "stderr", memoryview, whether its packet ends)` |
| `MAX_SHELL_PACKET` | the longest packet that is accepted: 16 MiB |

- An error of the protocol is returned and not raised, beside the output that came before
  it. `details["reason"]` is `"empty_exit_packet"`, `"packet_too_long"` or
  `"data_after_exit"`.
- `"data_after_exit"` can come together with an exit status. The status is valid.
- `feed()` gives views of the bytes that it got. Keeping a small one keeps the whole read;
  `collect_events()` and `collect_parts()` copy.
- Nothing limits the whole output. Count it yourself when a command can print without end.
- `"data_after_exit"` comes also for each further read that is not empty, so stop reading at a status or an
  error.
