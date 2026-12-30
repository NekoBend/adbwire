# The adb server and the adb program

- [Which server adbwire connects to](#which-server-adbwire-connects-to)
- [Starting the adb server](#starting-the-adb-server)
- [How adb is found](#how-adb-is-found)

## Which server adbwire connects to

adbwire connects only to the adb server. The first of these that is set gives
the address:

| Order | Source | Holds |
| --- | --- | --- |
| 1 | the `adb_server` argument | the whole address |
| 2 | `ADB_SERVER_SOCKET` | the whole address |
| 3 | `ANDROID_ADB_SERVER_ADDRESS` and `ANDROID_ADB_SERVER_PORT` | the host and the port of one address |
| 4 | nothing is set | `127.0.0.1:5037` |

- A whole address is written `tcp:HOST:PORT`: `tcp:127.0.0.1:5037`, or
  `tcp:[::1]:5037` with an IPv6 address in brackets.
- An empty variable counts as unset.
- When `ADB_SERVER_SOCKET` is used, the two other variables are not read, so a
  malformed one among them is ignored.
- `ANDROID_ADB_SERVER_ADDRESS` holds the host alone, an IPv6 address in brackets
  here too: `[::1]`.
- Of the two variables in row 3, a missing or empty one takes its default,
  `127.0.0.1` or `5037`. A malformed port raises `AdbVariableError` even when
  the host is valid.
- The host is an IP address or `localhost`, which means `127.0.0.1` without a
  lookup. A form that adbwire does not support (another host name, `tcp:PORT`
  without a host, `unix:`) is an error, never ignored.

`resolve_server_address()`, `devices()`, `device_details()` and device objects
follow this order. `AdbClient` does not: it takes the `ServerAddress` that you
give it.

adbwire opens no other network connection and makes no DNS lookup itself.
Windows can do both when adb is looked for
[in a network folder](#network-folders-on-windows).

## Starting the adb server

adbwire runs `adb start-server` when all of this is true:

- it cannot connect;
- no address was chosen;
- starting was not turned off with `start_server=False`;
- adb was found. An `AdbClient` that you make yourself does not look for it: pass
  `adb_path`, for example `find_adb()`.

It does so at most once per client object as long as its requests do not
overlap. Two at the same moment, from two threads, can each run it.

### When an address counts as chosen

- Passing `tcp:127.0.0.1:5037` counts as choosing it.
- A non-empty `ANDROID_ADB_SERVER_ADDRESS` counts as a chosen address for every
  `AdbClient`, whatever address the client was given.
- A `ServerAddress` that you make yourself counts as chosen, also for
  `127.0.0.1` and `5037`. Only with `is_default=True` and exactly that host and
  port does it count as the default.

### Device objects

A device object that is used for one request at a time never starts a server once
it has begun [pinning](pinning.md). The device listing made when the object is
created comes before that, so it can start the server, also with `pin=True`.

### What the server gets

- The call has a fixed argument list and an empty standard input, and never goes
  through a shell.
- The server gets `ADB_MDNS=0`, so it sends no mDNS queries to the local network.
- It gets none of the variables that choose a server address. The rest of the
  environment is passed on unchanged.
- It keeps running afterwards, like any adb server.

### How long it can take

Without `start_timeout`:

| `adb start-server` | What adbwire does |
| --- | --- |
| ends with 0 | looks for the server for 5 more seconds; a single look can take the client's timeout |
| ends with another status | looks once more |
| does not end within 30 seconds | does not look again |

- `start_timeout` of `AdbClient`, more than 0 and at most 3600 seconds, takes the
  place of the 30 and the 5 seconds: one limit for adb and the looks together.
- Creating and stopping the process of adb can take longer than that limit, and
  leaves less time for the looks.
- When a process that adb left behind keeps the output open until the time is
  over, adb counts as one that did not end in time, also when it has ended
  itself. On Windows this can take much longer than the limit.
- What `adb start-server` prints is kept in memory while it runs, without a
  limit on its size.

### When no server comes up

The `details` of the error can have two more entries. They are not in the
message.

| Entry | Holds | Missing when |
| --- | --- | --- |
| `start_exit_status` | the exit status of adb | adb did not end, or its output was not read, before the time was over |
| `start_output` | the first 200 characters that adb printed: its errors, then its output, without white space at the ends | nothing is left of that, or `start_output_limit` is 0 |

`start_output_limit` of `AdbClient` changes the 200. The length is counted before
unusual characters are escaped.

## How adb is found

`devices()`, `device_details()` and device objects look for adb only when the
server may be started, or when the argument is given. Calling `find_adb()` always
looks. The order:

1. the `adb` argument
2. the calling tool's own variable, when the tool names one
3. `ADBWIRE_ADB`
4. `adb` on `PATH`
5. `platform-tools/adb` under `ANDROID_HOME`, then under `ANDROID_SDK_ROOT`

**Only trusted folders and files should stand in these places.** The adb that is
found runs with the rights of your program, and adbwire does not check who made
it.

### The argument and the variables (1 to 3)

- They hold a path, or a name without a folder (`adb`), which is searched on
  `PATH`. An empty variable counts as unset.
- An adb named there that is missing, not executable or, on Windows, not an
  `.exe` file is a `ValueError`. The search does not go on to the next source.
- A path that ends in a separator names a folder and is refused.
- `Path("./adb")` is the bare name, because pathlib drops the `./`. For a file in
  the current folder pass the string `"./adb"`, on Windows `"./adb.exe"`.

### `PATH` and the SDK folders (4 and 5)

- A file that is not executable or, on Windows, not an `.exe` file is skipped.
- Empty and relative `PATH` entries and relative SDK folders are ignored. The
  current folder is never searched implicitly.
- Quotes around a `PATH` entry are removed on Windows only.

### On Windows

- The name `adb` means `adb.exe`.
- <a id="network-folders-on-windows"></a>A network path such as
  `\\server\share` is an absolute path too. When one stands in these places,
  looking for adb there makes Windows look up and contact that server. That
  happens before adbwire connects to the adb server, and also when that already
  runs.

### `adb_path` of `AdbClient`

It takes only an absolute path, and on Windows only an `.exe` file. What
`find_adb()` returns always qualifies.
