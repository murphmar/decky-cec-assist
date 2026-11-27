import { describe, expect, it } from "vitest";
import {
  Config,
  ViewState,
  WakeReport,
  cecdText,
  clock,
  formatDuration,
  releaseText,
  sourceDetail,
  statusHint,
  statusText,
  wakeDetail,
  wakeTitle,
} from "../../src/view";

const config: Config = {
  version: 1,
  enabled: true,
  unknownWakeBlocks: false,
  releaseOnButton: true,
  releaseOnNewDevice: true,
  releaseOnSteamInput: true,
  pauseCecd: false,
  keepAddress4Free: true,
  streamGuard: true,
  sourceOverrides: {},
  block: null,
};

const at = (h: number, m: number) => new Date(2026, 10, 25, h, m).getTime();

function view(over: Partial<ViewState> = {}): ViewState {
  return {
    state: "idle",
    reason: "",
    since: null,
    config,
    lastWake: null,
    lastRelease: null,
    cecd: { bus: "system", pid: 812 },
    guardInstalled: false,
    sleepHook: true,
    streaming: "",
    causes: [],
    warnings: [],
    ...over,
  };
}

const wake = (over: Partial<WakeReport> = {}): WakeReport => ({
  kind: "remote",
  counter: "wakeupCount",
  sources: [],
  time: at(21, 5),
  sleptS: 5400,
  ...over,
});

describe("status", () => {
  it("describes each state", () => {
    expect(statusText(view())).toBe("Ready");
    expect(statusText(view({ config: { ...config, enabled: false } }))).toBe("Ready");
    expect(statusText(view({ config: { ...config, enabled: false, streamGuard: false } }))).toBe(
      "Off: the TV turns on and switches as usual",
    );
    expect(statusText(view({ state: "armed" }))).toBe("Going to sleep");
    expect(statusText(view({ state: "blocking", causes: ["network"] }))).toBe(
      "Leaving the TV alone after a network wake",
    );
    expect(statusText(view({ state: "blocking", causes: ["stream"], streaming: "iPhone" }))).toBe(
      "Leaving the TV alone while streaming to iPhone",
    );
    expect(statusText(view({ state: "blocking", causes: ["stream"] }))).toBe(
      "Leaving the TV alone while streaming to another device",
    );
  });

  it("says what ends the wait", () => {
    expect(statusHint(view())).toBe("");
    expect(statusHint(view({ state: "blocking", causes: ["network"] }))).toBe(
      "It turns on when someone picks up a controller.",
    );
    expect(statusHint(view({ state: "blocking", causes: [] }))).toBe("It turns on when someone picks up a controller.");
    expect(statusHint(view({ state: "blocking", causes: ["stream"] }))).toBe("Back to normal when the stream ends.");
    expect(statusHint(view({ state: "blocking", causes: ["network", "stream"] }))).toBe(
      "After the stream, it turns on when someone picks up a controller.",
    );
  });

  it("says when things went back to normal", () => {
    expect(releaseText(view())).toBe("");
    expect(releaseText(view({ lastRelease: { why: "stream to iPhone ended", time: at(9, 7) } }))).toBe(
      "Back to normal at 09:07: stream to iPhone ended",
    );
  });
});

describe("last wake", () => {
  it("titles each kind", () => {
    expect(wakeTitle(wake())).toBe("Woken over the network: TV left alone");
    expect(wakeTitle(wake({ kind: "person" }))).toBe("Woken by a person: TV turned on");
    expect(wakeTitle(wake({ kind: "unknown" }))).toBe("Couldn't tell what woke it");
  });

  it("explains when and how an unknown wake was treated", () => {
    expect(wakeDetail(wake(), false)).toBe("21:05, after 1 h 30 min asleep");
    expect(wakeDetail(wake({ kind: "unknown", time: 0 }), false)).toBe("after 1 h 30 min asleep · treated as a person");
    expect(wakeDetail(wake({ kind: "unknown" }), true)).toContain("treated as a network wake");
  });

  it("describes sources", () => {
    const src = {
      name: "0000:00:02.1",
      delta: 1,
      category: "network",
      override: "" as const,
      decision: "remote" as const,
    };
    expect(sourceDetail(src)).toBe("network · counts as network");
    expect(sourceDetail({ ...src, category: "input", override: "person", decision: "person" })).toBe(
      "controller, USB or button · counts as a person (set by you)",
    );
    expect(sourceDetail({ ...src, category: "other", override: "ignore", decision: "ignore" })).toBe(
      "system · ignored (set by you)",
    );
    expect(sourceDetail({ ...src, category: "weird" })).toBe("weird · counts as network");
  });
});

describe("formatting", () => {
  it.each([
    [4.6, "5s"],
    [59, "59s"],
    [61, "1 min"],
    [3599, "60 min"],
    [3600, "1 h"],
    [5400, "1 h 30 min"],
    [36_000, "10 h"],
  ])("formatDuration(%d) = %s", (s, text) => expect(formatDuration(s)).toBe(text));

  it("formats clock times", () => {
    expect(clock(at(7, 3))).toBe("07:03");
    expect(clock(null)).toBe("");
    expect(clock(undefined)).toBe("");
  });

  it("describes cecd", () => {
    expect(cecdText(view())).toBe("HDMI-CEC service: system bus, pid 812");
    expect(cecdText(view({ cecd: { bus: "user", pid: null } }))).toBe("HDMI-CEC service: user bus");
    expect(cecdText(view({ cecd: null }))).toBe("HDMI-CEC service not found");
  });
});
