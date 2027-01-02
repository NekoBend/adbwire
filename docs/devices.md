# Listing and choosing devices

- [Choosing a device](#choosing-a-device)
- [API level and emulator](#api-level-and-emulator)
- [A list that you fetched yourself](#a-list-that-you-fetched-yourself)
- [Serials that cannot be trusted](#serials-that-cannot-be-trusted)

## Choosing a device

`devices()` lists the devices that the adb server knows, in every state.
`select_device()` takes from such a list:

1. the serial that you pass, else
2. the one named in `ANDROID_SERIAL` (empty counts as unset), else
3. the only device that is ready.

No ready device, or several with no serial requested, is an error.

`devices()` [can start the adb server](connecting.md#starting-the-adb-server).
`devices(start_server=False)` never does.

## API level and emulator

`device_details()` lists the devices too, and asks each ready one for its API
level and whether it is an emulator. It does not ask one whose serial
[is not exact](#serials-that-cannot-be-trusted). A value that was not asked for or
could not be read is `None`; it does not fail the listing. A device that does not have
the property for emulators counts as none, so `False` is no proof.

## A list that you fetched yourself

`parse_devices()` reads the answer of the adb server to `host:devices-l`, for code
that talks to the server in its own way, for example with asyncio. It opens no
connection. `select_device()` takes its result.
[protocol.md](protocol.md) shows how to ask for the list.

```python
from adbwire.adb import parse_devices

raw = b"emulator-5554          device product:sdk model:Pixel transport_id:1\n"
for info in parse_devices(raw):
    print(info.serial, info.state, info.serial_exact)
```

- Pass only the list of a successful answer: the bytes after the status `OKAY` and
  the length. The text of a `FAIL` could be read as a device.
- A line without a serial and a state is skipped, and so is one that begins with a
  space, or with `(no serial number)` and no space behind it. An empty answer gives an
  empty list.
- Only plain spaces separate. A state with other white space in it, such as a no-break
  space, is another state than `device`, so the device is not ready.
- A device without a serial has the text `(no serial number)` as its serial, with
  `serial_exact` true. Send no request by that text.
- `serial_exact` says only whether the serial was valid UTF-8. A device is listed also
  when its serial is too long for a request or holds control characters, and when
  `select_device()` refuses it.
- `parse_devices_l()` takes text instead. A text no longer shows whether a serial
  [was exact](#serials-that-cannot-be-trusted).

## Serials that cannot be trusted

**A serial that is not valid UTF-8** is shown with U+FFFD, and `serial_exact` of
its `DeviceInfo` is `False`. A request by the shown text does not reach that
device. It can reach another one whose real serial looks the same, for which
`serial_exact` is `True`.

- `select_device()` and device objects refuse such a device.
- `device_details()` lists it without asking it anything.
- With `AdbClient` you can still send to it: use its `transport_id` when it has
  one. Without one, send it nothing.

**A serial with a plain space or a line feed in it** cannot be told from the end
of the serial or of its line. It is not read whole, and `serial_exact` does not
show it. White space of other kinds is kept.
