# CEC Assist

**Stops the Steam Machine fighting the rest of your TV setup over HDMI-CEC.**

CEC Assist is a [Decky Loader](https://decky.xyz) plugin for the Steam Machine. HDMI-CEC lets the devices plugged into a TV turn it on and switch its input. SteamOS uses it a little too eagerly, and CEC Assist fixes three problems:

- **Network wakes turn the TV on.** When a phone or a Steam Deck in another room wakes the Steam Machine over the network to stream a game, SteamOS turns the living-room TV on and switches it over, interrupting whatever was on. CEC Assist leaves the TV alone until someone picks up a controller.
- **Streaming switches the TV.** While you stream from the Steam Machine with Steam Link or Remote Play, pressing the Steam button on the streaming controller switches the TV to the Steam Machine. CEC Assist leaves the TV alone for as long as the stream runs.
- **Other players' remotes stop working.** The Steam Machine can take an Apple TV's (or another player's) HDMI-CEC spot while it sleeps, and that player's remote can then no longer switch the TV. CEC Assist stops that happening.

Everything else works as before: pick up a controller, press the power button or use the TV remote, and the TV turns on and switches to the Steam Machine.

<p align="center">
  <img src="docs/images/panel-streaming.png" width="320" alt="The CEC Assist panel while an iPhone is streaming: it's leaving the TV alone until the stream ends, with a Turn the TV on button and three switches, all on: Don't turn on the TV for network wakes, Don't switch the TV while streaming, and Don't interfere with other players.">
</p>

## Install

CEC Assist isn't in the Decky Plugin Store. Install it from a URL:

1. In Decky's settings (Quick Access Menu → Decky tab → gear icon), turn on **Developer mode**.
2. In the **Developer** section, choose **Install Plugin from URL** and enter:
   ```
   https://github.com/murphmar/decky-cec-assist/releases/latest/download/cec-assist.zip
   ```
3. Confirm the install prompt. CEC Assist asks for root access (see [Safety](#safety)).

If an Apple TV's remote had already stopped switching the TV before you installed CEC Assist, restart the Apple TV once.

## Use

There's nothing to set up. Open **CEC Assist** in the Quick Access Menu to see:

- **What it's doing:** _Ready_, or _Leaving the TV alone_ and why. **Turn the TV on** ends that straight away.
- **Settings**, all on by default:
  - **Don't turn on the TV for network wakes**
  - **Don't switch the TV while streaming**
  - **Don't interfere with other players**
- **Troubleshooting**, for when something isn't right. It shows what woke the Steam Machine last time, and has a few extra options, a self-test, and buttons to try things out.

<p align="center">
  <img src="docs/images/panel-troubleshooting.png" width="320" alt="CEC Assist's Troubleshooting section: Last wake, the switches for what turns the TV on after a network wake, More options, and Run self-test.">
</p>

### Checking it works

1. Open **Troubleshooting** and press **Run self-test**. It should say _Self-test passed_. If it doesn't, please [open an issue](https://github.com/murphmar/decky-cec-assist/issues/new/choose).
2. Put the Steam Machine to sleep, switch the TV to another input, and wake the Steam Machine over the network.
3. The TV should stay as it was, and the panel should say _Leaving the TV alone after a network wake_.

If the TV turned on anyway, look at **Last wake** under **Troubleshooting**. If it says _Couldn't tell what woke it_, or the network wake shows as a person, set your network card's source to **Network** and try again.

### Good to know

- **Moonlight and other non-Steam streaming apps** aren't noticed, because Steam doesn't know about them. **Don't turn on the TV for network wakes** still covers the wake itself.
- **When unsure, it turns the TV on.** If it can't tell what woke the Steam Machine, it assumes a person did. **Leave the TV alone if unsure**, under **Troubleshooting**, changes that.
- **If another device's controller turns the TV on**, turn off **Steam sees controller input** under **Troubleshooting**. A Steam controller then won't turn the TV on by itself; use **Turn the TV on** instead.
- **If the TV still switches** after a network wake, try **Pause HDMI-CEC while leaving the TV alone**. The TV remote won't control Steam until the TV is turned on.

### Warnings

The panel shows a warning when something isn't working:

| Warning                                      | What to do                                                                                                                                    |
| -------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------- |
| HDMI-CEC seems to be off                     | Turn HDMI-CEC on in Steam's settings. Without it there's nothing for CEC Assist to do.                                                        |
| Couldn't keep the TV from waking             | Restart the Steam Machine. If it keeps happening, [open an issue](https://github.com/murphmar/decky-cec-assist/issues/new/choose).            |
| The self-test failed                         | A SteamOS update may have changed how HDMI-CEC works. Please [open an issue](https://github.com/murphmar/decky-cec-assist/issues/new/choose). |
| The TV can't be woken right now              | Press **Turn the TV on**. CEC Assist also tries again on the next wake and the next start.                                                    |
| Couldn't hook into sleep                     | Nothing. Network wakes are still caught, just a moment after waking.                                                                          |
| Couldn't stop interfering with other players | Restart the Steam Machine. Until then an Apple TV's remote may stop switching the TV.                                                         |

## How it works

**Don't interfere with other players** adds a one-line drop-in to `cecd`'s config, `logical_address = "record"`, so `cecd` registers as a recording device (address 1).

For network wakes: when the machine wakes, CEC Assist compares the kernel's wakeup counters with how they were before it slept. If a network device woke it, it blocks the TV wake in both places SteamOS does it: a D-Bus policy refuses `steamos-manager`'s `Wake` request to `cecd`, and a small drop-in config turns off `cecd`'s own wake-the-TV and sleep-when-the-TV-is-off settings. Nothing else about HDMI-CEC changes, and your Steam settings stay as they are. When someone uses the machine, it removes both and wakes the TV itself. While a Steam stream runs, the panel tells the backend, which puts the same block in place and ignores Steam's controller input until the stream ends.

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

- **Last tested on:** a Steam Machine on SteamOS 3.10.0 Preview, with an LG OLED TV, an Apple TV and a Sonos Arc Ultra. See the [test results](docs/TESTING.md#results).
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
