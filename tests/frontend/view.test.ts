import { describe, expect, it } from "vitest";
import {
  Config,
  ViewState,
  WakeReport,
  cecdText,
  clock,
  formatDuration,
  sourceDetail,
  statusText,
  streamText,
  wakeDetail,
  wakeTitle,
} from "../../src/view";

const config: Config = {
  version: 1,
  enabled: true,
  armBeforeSleep: true,
  unknownWakeBlocks: false,
  wakeTvOnRelease: true,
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

describe("statusText", () => {
  it("describes each state", () => {
    expect(statusText(view())).toBe("On: the TV is left alone after network wakes");
    expect(statusText(view({ state: "armed" }))).toBe("Going to sleep");
    expect(statusText(view({ state: "blocking", since: at(9, 7), reason: "Woken by network" }))).toBe(
      "Leaving the TV alone since 09:07 (Woken by network)",
    );
    expect(statusText(view({ state: "blocking" }))).toBe("Leaving the TV alone (network wake)");
    expect(statusText(view({ config: { ...config, enabled: false } }))).toBe(
      "Off: the TV wakes after every wake, as SteamOS does",
    );
  });
});

describe("last wake", () => {
  it("titles each kind", () => {
    expect(wakeTitle(wake())).toBe("Network wake: TV left alone");
    expect(wakeTitle(wake({ kind: "person" }))).toBe("Woken by a person or device: TV woken");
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
    expect(sourceDetail(src)).toBe("network device · counts as network");
    expect(sourceDetail({ ...src, category: "input", override: "person", decision: "person" })).toBe(
      "input or other device · counts as a person (your choice)",
    );
    expect(sourceDetail({ ...src, category: "other", override: "ignore", decision: "ignore" })).toBe(
      "system · ignored (your choice)",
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
    expect(cecdText(view())).toBe("cecd on the system bus (pid 812)");
    expect(cecdText(view({ cecd: { bus: "user", pid: null } }))).toBe("cecd on the user bus");
    expect(cecdText(view({ cecd: null }))).toBe("cecd not found");
  });
});

describe("streamText", () => {
  it("describes the stream", () => {
    expect(streamText(view())).toBe("Not streaming");
    expect(streamText(view({ streaming: "iPhone", causes: ["stream"] }))).toBe("Streaming to iPhone: TV left alone");
    expect(streamText(view({ streaming: "iPhone", causes: ["network"] }))).toBe("Streaming to iPhone");
  });
});
