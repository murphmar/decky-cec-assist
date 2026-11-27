# Changelog

All notable changes to CEC Assist are listed here.

## [0.1.0] - Unreleased

First version. Developed as **CEC Wake Guard** and renamed before release, as the plugin grew from one fix into a general HDMI-CEC helper. Installing CEC Assist takes over CEC Wake Guard's settings and removes the files and sleep lock it left behind; uninstall CEC Wake Guard afterwards.

### Added

- Leaves the TV alone after a network (Wake-on-LAN) wake. It works out what woke the machine from the kernel's wakeup counters, and blocks `steamos-manager`'s request for `cecd` to wake the TV with a D-Bus policy.
- Also turns off `cecd`'s own TV wake and its sleep-when-the-TV-is-off while blocking, with a drop-in in `~/.config/cecd/config.d`. On SteamOS 3.10 `cecd` does both by itself after a resume, which a D-Bus block alone doesn't stop. After a wake a person caused, the plugin wakes the TV itself if Steam's **wake the TV** setting is on.
- Wake causes were checked against counters recorded on a Steam Machine: only network cards with Wake-on-LAN on count as network; only USB, the power button and CEC count as a person; sources that tick on every wake are ignored.
- `scripts/replay_wakes.py`, which shows how a machine's wakes are classified, from recorded counters.
- The sleep lock ends with the plugin's process, and leftover locks from earlier runs are ended at start-up, so a reinstall can't leave every sleep waiting for logind's timeout.
- Wakes from a controller, the power button or the TV remote turn the TV on as usual.
- Blocks before sleeping (through a logind delay lock), so the block is already in place when the machine wakes. Wakes are also noticed by a clock check if logind's signal is missed.
- Restores HDMI-CEC and wakes the TV when someone uses the machine: a button press, a controller connecting, or Steam seeing controller input. Remote Play and other virtual input doesn't count.
- Quick Access panel:
  - a one-line status, and **Turn the TV on** while the TV is being left alone;
  - three settings, one for each fix;
  - warnings in plain language when something isn't working;
  - **Troubleshooting**, hidden until opened: **Last wake** with what each wakeup source counted as and a choice to override it, what turns the TV on after a network wake, extra options, **Run self-test**, **Act as if woken over the network** and **Turn the TV on now**.
- Picks up an active block again after Decky or the plugin restarts on the same boot; cleans up after a reboot or crash.
- **Keep other players' remotes working** (on by default): registers the Steam Machine on HDMI-CEC as a recording device (address 1) instead of a playback device (address 4), so it can't take the address of an Apple TV or other player while it sleeps. That had left the Apple TV's remote unable to switch the TV.
- **Don't switch the TV while streaming** (on by default): while a Steam Link or Remote Play stream is running, the TV wake and input switch are blocked, and Steam controller input (which includes the streaming device's controller) doesn't end the block. Pressing Guide on a phone streaming with Steam Link had switched the TV to the Steam Machine. The block ends with the stream, without waking the TV. Moonlight and other non-Steam streams aren't detected.
- **Pause HDMI-CEC while leaving the TV alone** option, for TVs that still switch input.
- About 160 automated tests:
  - the engine's scenarios;
  - Hypothesis stress tests of thousands of random event sequences;
  - the machine-facing code against a pretend `/sys` and `/dev/input`;
  - the policy against a real `dbus-daemon`.
- A safety check that limits the plugin to root for the D-Bus block, three allow-listed programs, two writable files, and no network.
- CI, CodeQL code scanning, Dependabot, and releases built on GitHub with a checksum and signed build provenance, as in Gaugeshift.
