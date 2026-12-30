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
