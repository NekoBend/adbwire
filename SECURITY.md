# Security policy

## Reporting a vulnerability

Report a suspected vulnerability privately through GitHub: on the repository's **Security** tab, choose **Report a vulnerability**. This is the only channel for reports; there is no email address. Please do not open a public issue for a vulnerability. When you are not sure whether something is a security problem, report it privately anyway.

Please include the adbwire commit you ran (the version number does not identify a snapshot), your operating system and Python version, your Platform-Tools version (`adb version`) and the Android version or API level of the device.

What a device or the adb server prints can hold personal data. Leave such data out of a report, or replace it with made-up text.

## Supported versions

adbwire is alpha software, and no version is tagged yet. Only the latest commit on the `main` branch is supported.

## What counts as a vulnerability

Any way to make adbwire break a network, process or privacy rule that its documentation states is a vulnerability. For example:

- adbwire connects to an address other than the adb server it was given or found in the environment, or makes a DNS lookup.
- adbwire starts a program other than `adb start-server`, starts it through a shell, or starts it when an address was chosen or starting the server was turned off.
- An adb server that adbwire starts itself gets `ADB_SERVER_SOCKET`, `ANDROID_ADB_SERVER_ADDRESS` or `ANDROID_ADB_SERVER_PORT` from the environment, or does not get `ADB_MDNS=0`.
- adbwire sends a request to the device on its own that is not one of the reads it uses to list, choose and prove a device.

What a caller sends through adbwire (a `shell:` or `exec:` command, a pushed file) is the caller's. A program that uses adbwire has its own security policy for what it sends.
