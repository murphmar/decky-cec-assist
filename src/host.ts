// Connects the panel to the Python backend, which makes every decision.

import { addEventListener, callable, removeEventListener, toaster } from "@decky/api";
import { onControllerButton, onStreamChanged, throttle } from "./steam";
import type { Override, SettingKey, ViewState } from "./view";

const getState = callable<[], ViewState>("get_state");
const setSetting = callable<[key: SettingKey, value: boolean], ViewState>("set_setting");
const setSourceOverride = callable<[name: string, mode: Override], ViewState>("set_source_override");
const releaseNow = callable<[], ViewState>("release_now");
const simulateNetworkWake = callable<[], ViewState>("simulate_network_wake");
const testGuard = callable<[], { blocked: boolean; message: string }>("test_guard");
const wakeTvNow = callable<[], { ok: boolean; message: string }>("wake_tv_now");
const steamInput = callable<[detail: string], void>("steam_input");
const setStreaming = callable<[client: string], void>("set_streaming");
const backendLog = callable<[level: string, message: string], void>("log");

export function log(level: "info" | "warning" | "error", message: string) {
  const line = `[CEC Assist] ${message}`;
  if (level === "error") console.error(line);
  else if (level === "warning") console.warn(line);
  else console.log(line);
  backendLog(level, message).catch(() => {});
}

/** The latest state from the backend, shared by the panel and the input hook. */
class Store {
  view: ViewState | null = null;
  private listeners = new Set<(v: ViewState) => void>();

  set(v: ViewState) {
    this.view = v;
    for (const l of this.listeners) {
      try {
        l(v);
      } catch (e) {
        log("error", `Panel update failed: ${e}`);
      }
    }
  }

  subscribe(l: (v: ViewState) => void): () => void {
    this.listeners.add(l);
    if (this.view) l(this.view);
    return () => this.listeners.delete(l);
  }
}

export const store = new Store();

const update = (p: Promise<ViewState>) =>
  p.then((v) => store.set(v)).catch((e) => log("error", `Backend call failed: ${e}`));

export const actions = {
  refresh: () => update(getState()),
  setSetting: (key: SettingKey, value: boolean) => update(setSetting(key, value)),
  setSourceOverride: (name: string, mode: Override) => update(setSourceOverride(name, mode)),
  releaseNow: () => update(releaseNow()),
  simulateNetworkWake: () => update(simulateNetworkWake()),
  async testGuard() {
    const r = await testGuard();
    toaster.toast({
      title: r.blocked ? "Self-test passed" : "Self-test failed",
      body: r.blocked ? "CEC Assist can keep the TV from waking." : r.message,
    });
    await actions.refresh();
  },
  async wakeTvNow() {
    const r = await wakeTvNow();
    toaster.toast({ title: r.ok ? "TV turned on" : "Couldn't turn the TV on", body: r.ok ? "" : r.message });
    await actions.refresh();
  },
};

/** Subscribes to the backend and Steam. Returns a disconnect function. */
export function connect(): () => void {
  const unsubs: Array<() => void> = [];
  const stateListener = addEventListener<[ViewState]>("state", (v) => store.set(v));
  unsubs.push(() => removeEventListener("state", stateListener));
  const notifyListener = addEventListener<[string, string]>("notify", (title, body) => toaster.toast({ title, body }));
  unsubs.push(() => removeEventListener("notify", notifyListener));

  // Only bother the backend while it's blocking and wants to hear about it.
  const report = throttle((what: string) => {
    const v = store.view;
    if (v?.state === "blocking" && v.config.releaseOnSteamInput) steamInput(`Steam: ${what}`).catch(() => {});
  }, 1000);
  unsubs.push(onControllerButton(report));

  // The backend decides what a stream means; just tell it.
  unsubs.push(
    onStreamChanged((client) => {
      setStreaming(client).catch((e) => log("warning", `Couldn't report the stream: ${e}`));
    }),
  );

  void actions.refresh();
  return () => unsubs.forEach((u) => u());
}
