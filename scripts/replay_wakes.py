#!/usr/bin/env python3
"""Shows how CEC Wake Guard classifies this machine's wakes. Read-only.

Run on the Steam Machine from the plugin's folder (or with its py_modules
folder next to this script):

    python3 scripts/replay_wakes.py --snapshot > before.txt
    # sleep, wake it one way, then the same into after.txt
    python3 scripts/replay_wakes.py before.txt after.txt [more before/after pairs]
"""

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "py_modules"))
sys.path.insert(0, os.path.join(HERE, "py_modules"))


def snapshot() -> None:
    for d in sorted(os.listdir("/sys/class/wakeup")):
        p = f"/sys/class/wakeup/{d}"
        name, w, e = (open(f"{p}/{f}").read().strip() for f in ("name", "wakeup_count", "event_count"))
        print(f"{d}|{name}|{w}|{e}|")


def replay(pairs: list[str]) -> None:
    from wakeguard import system
    from wakeguard.engine import diff_wake

    live = system.read_wakeup_sources()
    print("Sources that aren't 'other' on this machine:")
    for name, s in sorted(live.items()):
        if s["category"] != "other":
            print(f"  {name:22} {s['category']:8} {s['device']}")
    print("Network cards that can wake it:", system.wake_enabled_net_devices())

    def load(path):
        out = {}
        for line in open(path):
            _, name, w, e, _dev = line.rstrip("\n").split("|")
            category = live.get(name, {}).get("category", "other")
            out[name] = {"wakeupCount": int(w), "eventCount": int(e), "category": category}
        return out

    for before, after in zip(pairs[::2], pairs[1::2], strict=False):
        r = diff_wake(load(before), load(after), {})
        print(f"\n{before} -> {after}: {r['kind']} (counter {r['counter']})")
        for s in r["sources"]:
            print(f"  {s['name']:22} +{s['delta']:<3} {s['category']:8} -> {s['decision']}")


if __name__ == "__main__":
    if sys.argv[1:] == ["--snapshot"]:
        snapshot()
    else:
        replay(sys.argv[1:])
