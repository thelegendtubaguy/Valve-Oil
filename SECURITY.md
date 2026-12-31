# Security

## Report a vulnerability

Use [**Report a vulnerability**](https://github.com/thelegendtubaguy/valve-oil/security/advisories/new) on this repository's Security tab. Only the maintainer sees the report. Please don't open a public issue for it.

Say which release and printer you found it on, what someone could do with it, and how to reproduce it. Leave out your own passwords and addresses. A report written with an AI tool is welcome once you've checked that what it says happens.

Only the latest release gets fixes.

## What counts

QIDI's printers trust the network they're on. Every one leaves the factory with the same public password, and Moonraker lets any device on a private network change its configuration, which is enough to run anything on the printer. Valve Oil keeps that trust, so what a device on your network can do through it isn't a vulnerability by itself.

These are:

- Someone who isn't on your network getting onto the printer through Valve Oil.
- Someone changing what a release installs, on the way to the printer or in how it's built.
- Valve Oil giving away a password or token it keeps, such as a network share's or a notification service's.
- Valve Oil letting someone in who [a changed `qidi` password](docs/install.md#the-qidi-password) should keep out.
- A file that does more than print, such as a G-code file or a shared chart that runs code.

## Protect your printer

- Don't forward a port to the printer from the internet. For access from outside, use a private network such as [Tailscale or ZeroTier](docs/addons.md).
- Change the [`qidi` password](docs/install.md#the-qidi-password), which protects SSH and the SSH console.
- Keep the printer on a network whose devices you trust, or on one of its own.
- Look through a [support bundle](docs/troubleshooting.md) before you attach it to an issue.
