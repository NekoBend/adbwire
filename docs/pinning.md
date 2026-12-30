# Pinning a device object

A pinned device object that is used for
[one request at a time](#one-request-at-a-time) sends its requests to the
transport number on which it last proved the device. When the adb server gives the
device another number, a request can prove it again there; until then others are
refused. Some replacements [cannot be noticed](#what-a-pin-cannot-notice).

- [Device objects](#device-objects)
- [What a pin does](#what-a-pin-does)
- [One request at a time](#one-request-at-a-time)
- [After a failure](#after-a-failure)
- [What a pin cannot notice](#what-a-pin-cannot-notice)
- [Comparing devices yourself](#comparing-devices-yourself)

## Device objects

adbwire has no public device class to create directly. The classes behind a
device object are private base classes. The tools built on adbwire define their
own device classes on them.

Without a pin, the requests of a device object go by serial.

## What a pin does

A device object is pinned with `pin=True` or `pin_transport()`.

1. Pinning reads the identity of the device: emulator or not, serial number,
   build fingerprint and the kernel's boot id.
2. From then on the object sends its requests to the transport number on which it
   proved that identity.
3. Before each request it checks in the server's device list that the number
   still belongs to the same serial.

A serial that is [not exact](devices.md#serials-that-cannot-be-trusted) counts as
another one, also when it is shown the same.

## One request at a time

**Use a device object for one request at a time.** What this page says holds only
when no two requests through the same object overlap, for example from two
threads. When requests overlap:

- one can be sent without a fresh proof after another fails, either during the
  proof or between the last check and the write;
- an earlier proof can overwrite a later move of the pin, leaving it on an old
  transport number;
- a request that found the object not yet pinned can still go by serial after the
  pin was made.

## After a failure

A request through the pin failed, or the check found the number missing or
offline: from then on the object sends nothing but the identity read to any
device, until that read has returned the pinned identity again. The read goes to
the transport then listed for the serial, so it can reach a replacement.

| Request | What happens |
| --- | --- |
| a shell request marked read-only | may prove the device again, unless it is strict: the tool sends it so, or the command starts like one that changes the device |
| a shell request not marked read-only | does not start the identity read; it is refused, usually with `details["reason"]` equal to `pin_not_proven` |
| a change that a tool sends through the private `_call` with `strict=False` | the device is proven first, and the request is sent only after that |

The pin ends when the proof fails, or when the device had no readable boot id to
prove it by. The object then refuses every later request.

## What a pin cannot notice

- **The same identity:** a replacement that presents the same identity values,
  boot id included, cannot be told apart from the original.
- **The same serial and number:** a device that took over both goes unnoticed as
  long as no request failed and no check found the number missing or offline.
- **The last instant:** a swap between the check and the request goes unnoticed.

## Comparing devices yourself

Code without a device object can read the identity itself, for example to learn
after a reconnect whether the serial still means the same device. The names are in
`adbwire.select`; `parse_identity` is newer than v0.1.0a1:

| Name | What it is |
| --- | --- |
| `IDENTITY_COMMAND` | a shell command that only reads |
| `parse_identity(raw)` | its output, as bytes, turned into a `DeviceIdentity`; `None` unless it has four lines |
| `DeviceIdentity` | `emulator`, `serialno`, `fingerprint`, `boot_id` |

With `client` and `device` as at the top of the [README](../README.md):

```python
from adbwire.select import IDENTITY_COMMAND, parse_identity

before = parse_identity(client.shell(device.serial, IDENTITY_COMMAND))
```

### Missing values

A value that is missing proves nothing, neither the same device nor another one.
Compare a field only when it was read both times:

| Field | Missing when it is |
| --- | --- |
| `serialno`, `fingerprint` | empty |
| `boot_id` | empty; one that was cut short or is malformed becomes empty too |
| `emulator` | `False` can mean that the property was not there; it does not prove a physical device |

### What a difference means

Go through the rows from the top; the first one that fits counts. `serialno`,
`fingerprint` and `boot_id` are compared only when they were read both times,
`emulator` always.

| Row | What you see | It means |
| --- | --- | --- |
| 1 | `serialno` differs | another device, also when `boot_id` is the same |
| 2 | `fingerprint` differs | not decided: another device, or the same one after an update |
| 3 | `emulator` differs | not decided: `False` can be a missing value |
| 4 | `boot_id` was not read both times | not decided |
| 5 | `boot_id` is the same | the same boot of the same device, [as far as these values can tell](#what-a-pin-cannot-notice) |
| 6 | `boot_id` differs | not decided: the same device after a restart, **or another device** |

**Row 6 is the one to think about.** Two emulators can have the same `serialno` and
`fingerprint`, and so can two physical devices that do not give their serial number.
Decide in your code what happens then, and tell your user.

- For emulators the name of the virtual device can help: `getprop
  ro.boot.qemu.avd_name`, or `getprop ro.kernel.qemu.avd_name` on old images. Seen on
  Android 7, 16 and 17; one of the two was filled.
- `serialno` is what the device says of itself. It need not be the serial in the
  device list.
- The answer is about the moment of the read. The device can change right after it.
- `parse_identity()` limits no size. When you read from a connection of your own, limit
  how much you read.
