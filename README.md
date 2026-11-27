# CEC Assist

**Fixes HDMI-CEC on the Steam Machine when it shares a TV.**

CEC Assist is a [Decky Loader](https://decky.xyz) plugin for the Steam Machine. HDMI-CEC lets devices on one TV turn it on and switch its input, but SteamOS doesn't always play nicely with the rest of the setup. CEC Assist fixes three problems:

- **Other players lose their remote control of the TV.** The Steam Machine can take the HDMI-CEC address of an Apple TV (or another player) while it sleeps. That player then drops off HDMI-CEC, and its remote can no longer switch the TV to it. CEC Assist keeps that address free.
- **Network wakes take over the TV.** When the Steam Machine is woken over the network (Wake-on-LAN), for example to stream a game to a phone or another room, SteamOS turns the TV on and switches its input. CEC Assist's **wake guard** leaves the TV alone, and wakes it when someone picks up a controller.

- **Streaming takes over the TV.** While you stream from the Steam Machine with Steam Link or Remote Play, pressing the Guide (Steam) button on the streaming controller switches the TV to the Steam Machine. CEC Assist's **stream guard** leaves the TV alone for as long as a stream is running.

Wakes from a controller, the power button or the TV remote work exactly as before.

## Why

**Sharing the TV.** On HDMI-CEC every device has an address. Players such as the Steam Machine and an Apple TV share three: 4, 8 and 11. Each takes the first one nobody answers on. The Steam Machine signs on again every time the TV turns off or on, so if an Apple TV holding address 4 is asleep at that moment, the Steam Machine takes it. When the Apple TV wakes it still thinks 4 is its own, and its remote stops switching the TV, until the Apple TV is restarted.

**Network wakes.** SteamOS turns the TV on after **every** wake, in two ways: `steamos-manager` asks Valve's CEC service (`cecd`) to wake the TV, and `cecd` also does it by itself. `steamos-manager` does this even if "wake TV" is turned off ([ValveSoftware/SteamOS#2951](https://github.com/ValveSoftware/SteamOS/issues/2951)). That's what you want when you pick up a controller. It isn't what you want when a phone or a Steam Deck in another room wakes the machine to stream: the TV in the living room comes on and takes over whatever someone was watching. Turning HDMI-CEC off fixes that, but then the TV never wakes, and the TV remote no longer controls Steam.

## Features

### Sharing the TV

- **Keep address 4 free** (on by default) registers the Steam Machine as a recording device instead of a playback device, as Kodi does. It then uses address 1, so it never collides with an Apple TV or other player.

### Wake guard

- **Tells network wakes from everything else.** It reads the kernel's wakeup counters to see which device woke the machine. A network card with Wake-on-LAN on means a network wake; a controller, USB device, power button or the TV remote means a person. Devices that tick on every wake are ignored.
- **Blocks only the TV wake.** HDMI-CEC keeps working: the TV remote still controls Steam. While blocking, the machine also stays awake when the TV is off, so a stream isn't cut short.
- **Wakes the TV when someone sits down.** After a network wake, the first button press, a controller connecting, or Steam seeing controller input restores HDMI-CEC and turns the TV on. Remote Play and Moonlight input doesn't count.
- **Nothing to set up.** It works out which devices are network cards from the device tree. If your machine reports wakes differently, you can tell it what a source means in the panel.

### Stream guard

- **Leave the TV alone while streaming** (on by default). Steam tells the plugin when a Steam Link or Remote Play stream starts and ends. While one is running, the TV wake and input switch are blocked the same way as after a network wake, and controller input that Steam sees doesn't end the block, because it may come from the streaming device.
- **Ends with the stream.** When the stream stops, HDMI-CEC goes back to normal, without turning the TV on. A controller plugged into the Steam Machine still wakes the TV after the stream.
- Moonlight and other non-Steam streaming apps aren't detected, because Steam doesn't know about them.

### Both

- **Safe across restarts.** If Decky or the plugin restarts while blocking, it carries on. After a reboot, or when it's turned off, updated or uninstalled, HDMI-CEC is back to normal.

## Install

CEC Assist isn't in the Decky Plugin Store. Install it from a URL:

1. In Decky's settings (Quick Access Menu → Decky tab → gear icon), turn on **Developer mode**.
2. In the **Developer** section, choose **Install Plugin from URL** and enter:
   ```
   https://github.com/murphmar/decky-cec-assist/releases/latest/download/cec-assist.zip
   ```
3. Confirm the install prompt. CEC Assist asks for root access (see [Safety](#safety)).

## Use

There's nothing to do. Open **CEC Assist** in the Quick Access Menu to see:

- **Sharing the TV:** the **Keep address 4 free** switch.
- **Streaming:** the **Leave the TV alone while streaming** switch, and the device a stream is running to.
- **Wake guard:** whether it's on, and whether it's currently leaving the TV alone. **Restore HDMI-CEC and wake the TV** ends that straight away.
- **Wake guard: last wake:** what woke the machine last time and what each wakeup source counted as. If it got it wrong, pick what that source means: **Network**, **Person** or **Ignore**.
- **Wake guard: wake the TV again when…:** which kinds of input end the block, and whether to turn the TV on then.

### First time

1. Press **Test the block** (under **Wake guard: advanced**). It should say _Block works_. If it doesn't, please [open an issue](https://github.com/murphmar/decky-cec-assist/issues/new/choose).
2. Put the machine to sleep, switch the TV to another input, and wake the machine over the network.
3. The TV should stay as it was. Open the panel: **Last wake** should say _Network wake_ and list your network card, or the PCIe port it sits behind.

If it says _Couldn't tell what woke it_, or shows a source it counted as a person, set that source to **Network** and try again.

### Sharing the TV

**Keep address 4 free** is separate from the wake guard and on by default. If an Apple TV's (or other player's) remote had already stopped switching the TV before you installed CEC Assist, restart that player once so it takes its address back.

### Upgrading from CEC Wake Guard

CEC Assist was called CEC Wake Guard before. Install CEC Assist first, then uninstall CEC Wake Guard in Decky. CEC Assist takes over its settings and removes the files it left behind.

### Good to know

- **Steam controllers** are read by Steam itself, so the plugin learns about them from Steam (**Steam sees controller input**). Steam also reports a streaming device's controller this way, so this input is ignored while a Steam stream is running. If input from another device ever ends the block anyway, turn **Steam sees controller input** off. Then press a button on the controller after turning it on, or use **Restore** in the panel.
- **When unsure, it wakes the TV.** If both a network card and a controller (or other input) moved, or neither did, it treats the wake as a person's. You can change the second case with **Leave the TV alone if unsure**.
- **Also pause cecd** is a fallback for TVs that still switch input after a network wake. It pauses `cecd` while blocking, so the TV remote won't control Steam until the block ends.

### Warnings

| Warning                                         | What it means                                                                                             |
| ----------------------------------------------- | --------------------------------------------------------------------------------------------------------- |
| cecd isn't running                              | HDMI-CEC is off in Steam's settings, or SteamOS changed. There's nothing to block.                        |
| Couldn't block the TV wake                      | The D-Bus block couldn't be added. The TV may turn on after network wakes.                                |
| The block didn't stop a test wake               | **Test the block** got through. A SteamOS update may have changed how CEC works.                          |
| Couldn't restore the TV wake                    | The block couldn't be removed. Press **Restore**; it's also retried on the next wake and the next start.  |
| Couldn't hook into sleep                        | The block is added just after waking instead of before sleeping. It still works, with less timing margin. |
| Couldn't change the Steam Machine's CEC address | **Keep address 4 free** couldn't be applied. An Apple TV or other player may lose its address.            |

## How it works

**Keep address 4 free** adds a one-line drop-in to `cecd`'s config, `logical_address = "record"`, so `cecd` registers as a recording device (address 1).

For the wake guard: when the machine wakes, CEC Assist compares the kernel's wakeup counters with how they were before it slept. If a network device woke it, it blocks the TV wake in both places SteamOS does it: a D-Bus policy refuses `steamos-manager`'s `Wake` request to `cecd`, and a small drop-in config turns off `cecd`'s own wake-the-TV and sleep-when-the-TV-is-off settings. Nothing else about HDMI-CEC changes, and your Steam settings stay as they are. When someone uses the machine, it removes both and wakes the TV itself.

[ARCHITECTURE.md](ARCHITECTURE.md) describes the code in detail. The SteamOS parts it relies on aren't officially documented, so an update could break something. If that happens, it shows a warning, and the worst case is the TV waking as it did before.

## Safety

CEC Assist needs root, because blocking a D-Bus call means adding a policy file under `/etc/dbus-1`. Besides that, it listens to Steam's Remote Play status to know when a stream is running. It runs no programs except `busctl`, `systemd-inhibit` and `pgrep`, never uses a shell, writes only its settings file, that policy file and two `cecd` drop-ins in your home folder, and doesn't use the network. An automated check enforces all of this on every build. See [SECURITY.md](SECURITY.md).

## How this was made

CEC Assist was built by Mark with an AI coding assistant (Claude, by Anthropic), which wrote most of the code under Mark's direction and review, following the same approach as [Gaugeshift](https://github.com/murphmar/decky-gaugeshift). For that reason it isn't eligible for the Decky Plugin Store, which doesn't accept AI-written code.

To make it trustworthy anyway:

- **About 160 automated tests** run on every change, including randomized stress tests and a test against a real D-Bus daemon. The tests were also run against deliberately broken versions of the code to confirm they catch real bugs. See [docs/TESTING.md](docs/TESTING.md).
- **Each release is tested on real hardware** against a written checklist, with the results published.
- **Its permissions are limited** and checked automatically. See [Safety](#safety).
- **The code is documented** for review and maintenance. See [ARCHITECTURE.md](ARCHITECTURE.md).

## Support

- **Last tested on:** not yet tested on hardware. See the [test results](docs/TESTING.md#results).
- **Problems:** use the [bug report form](https://github.com/murphmar/decky-cec-assist/issues/new/choose), and attach the plugin's log and what the **Last wake** section showed.
- **Security issues:** see [SECURITY.md](SECURITY.md#reporting-a-security-problem).

## Development

Requirements: Node.js 22, Python 3.11+, `zip`, and (for the real-bus test) `dbus-daemon` and `busctl`. Run `corepack enable` once so `pnpm` matches the version pinned in `package.json`.

```sh
pnpm install
pnpm check            # types, formatting, tests with coverage, build, safety check, audit
pip install pytest pytest-cov pytest-timeout ruff hypothesis dbus-next
ruff check . && pytest tests/backend --cov=main --cov=cecassist
./package.sh          # writes out/cec-assist.zip
```

- `py_modules/cecassist/engine.py` makes all the decisions and doesn't touch the machine. It's tested in `tests/backend` against a simulated machine.
- `py_modules/cecassist/system.py` talks to sysfs, D-Bus, input devices and logind. `main.py` connects it to the engine and to Decky.
- `src/` is the Quick Access panel, and the Steam hook for controller input.
- `scripts/replay_wakes.py` shows how a machine's wakes are classified, from recorded wakeup counters. `scripts/cef_eval.py` runs one expression in Steam's UI through the local debugger port; during development it's used to ask Decky to install a build (`DeckyBackend.call('utilities/install_plugin', 'file:///…/cec-assist.zip', …)`), which shows Decky's normal install prompt.

Every push and pull request runs all checks. To release, add the version to `CHANGELOG.md`, update `version` in `package.json`, and push a matching tag such as `v0.1.0`.

## License

BSD 3-Clause. See [LICENSE](LICENSE). Based on the [Decky plugin template](https://github.com/SteamDeckHomebrew/decky-plugin-template).

Not affiliated with or endorsed by Valve. Steam, Steam Machine and SteamOS are trademarks of Valve Corporation.
