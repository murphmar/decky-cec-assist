// What the backend reports, and the text the panel shows for it. Kept free
// of React and Steam so it can be tested on its own.

export type GuardState = "idle" | "armed" | "blocking";
export type Decision = "remote" | "person" | "ignore";
export type Override = Decision | "";

export interface WakeSource {
  name: string;
  /** How much its counter moved during the sleep. */
  delta: number;
  /** What the device behind it is: "network", "input" or "other". */
  category: string;
  /** The user's choice for this source, or "" for automatic. */
  override: Override;
  /** What it counted as: the override, or what its category means. */
  decision: Decision;
}

export interface WakeReport {
  kind: "remote" | "person" | "unknown";
  counter: string | null;
  sources: WakeSource[];
  /** When it woke (ms since epoch). */
  time: number;
  sleptS: number;
}

export interface Settings {
  enabled: boolean;
  armBeforeSleep: boolean;
  unknownWakeBlocks: boolean;
  wakeTvOnRelease: boolean;
  releaseOnButton: boolean;
  releaseOnNewDevice: boolean;
  releaseOnSteamInput: boolean;
  pauseCecd: boolean;
  keepAddress4Free: boolean;
  streamGuard: boolean;
}

export type SettingKey = keyof Settings;

export interface Config extends Settings {
  version: number;
  sourceOverrides: Record<string, Decision>;
  block: { since: number; bootId: string; reason: string } | null;
}

export interface ViewState {
  state: GuardState;
  reason: string;
  since: number | null;
  config: Config;
  lastWake: WakeReport | null;
  lastRelease: { why: string; time: number } | null;
  cecd: { bus: string; pid: number | null } | null;
  guardInstalled: boolean;
  sleepHook: boolean;
  /** Device Steam is streaming to, or "". */
  streaming: string;
  /** Why the TV is being left alone: "network" and/or "stream". */
  causes: string[];
  warnings: { kind: string; message: string }[];
}

export const OVERRIDE_OPTIONS: { data: Override; label: string }[] = [
  { data: "", label: "Automatic" },
  { data: "remote", label: "Network: leave the TV alone" },
  { data: "person", label: "Person: wake the TV" },
  { data: "ignore", label: "Ignore this source" },
];

export function clock(ms: number | null | undefined): string {
  if (!ms) return "";
  const d = new Date(ms);
  return `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
}

export function statusText(v: ViewState): string {
  if (!v.config.enabled) return "Off: the TV wakes after every wake, as SteamOS does";
  switch (v.state) {
    case "blocking": {
      const at = clock(v.since);
      return `Leaving the TV alone${at ? ` since ${at}` : ""} (${v.reason || "network wake"})`;
    }
    case "armed":
      return "Going to sleep";
    default:
      return "On: the TV is left alone after network wakes";
  }
}

export function streamText(v: ViewState): string {
  if (!v.streaming) return "Not streaming";
  if (v.causes.includes("stream")) return `Streaming to ${v.streaming}: TV left alone`;
  return `Streaming to ${v.streaming}`;
}

export function wakeTitle(w: WakeReport): string {
  switch (w.kind) {
    case "remote":
      return "Network wake: TV left alone";
    case "person":
      return "Woken by a person or device: TV woken";
    default:
      return "Couldn't tell what woke it";
  }
}

export function wakeDetail(w: WakeReport, unknownBlocks: boolean): string {
  const at = clock(w.time);
  const parts = [`${at ? `${at}, ` : ""}after ${formatDuration(w.sleptS)} asleep`];
  if (w.kind === "unknown") parts.push(unknownBlocks ? "treated as a network wake" : "treated as a person");
  return parts.join(" · ");
}

export function formatDuration(seconds: number): string {
  if (seconds < 60) return `${Math.round(seconds)}s`;
  if (seconds < 3600) return `${Math.round(seconds / 60)} min`;
  const h = Math.floor(seconds / 3600);
  const m = Math.round((seconds % 3600) / 60);
  return m ? `${h} h ${m} min` : `${h} h`;
}

const CATEGORY_TEXT: Record<string, string> = {
  network: "network device",
  input: "input or other device",
  other: "system",
};

export function sourceDetail(s: WakeSource): string {
  const what = CATEGORY_TEXT[s.category] ?? s.category;
  const counted =
    s.decision === "remote" ? "counts as network" : s.decision === "person" ? "counts as a person" : "ignored";
  return `${what} · ${counted}${s.override ? " (your choice)" : ""}`;
}

export function cecdText(v: ViewState): string {
  if (!v.cecd) return "cecd not found";
  return `cecd on the ${v.cecd.bus} bus${v.cecd.pid ? ` (pid ${v.cecd.pid})` : ""}`;
}
