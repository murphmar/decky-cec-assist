// Thin wrappers around the Steam client APIs this plugin relies on.
// None of these are officially documented, so everything is defensive.

declare const SteamClient: any;

/**
 * Calls `cb` when a controller Steam reads sends a button press. Steam
 * controllers are read by Steam itself, so the backend can't see them.
 * Returns an unregister function. Missing APIs are skipped quietly.
 */
export function onControllerButton(cb: (what: string) => void): () => void {
  const unregisters: Array<() => void> = [];
  const keep = (handle: any) => {
    if (typeof handle?.unregister === "function") unregisters.push(() => handle.unregister());
  };
  const input = typeof SteamClient === "undefined" ? undefined : SteamClient?.Input;

  // Reports each controller's full state; a change to a non-zero button mask
  // is a press.
  if (typeof input?.RegisterForControllerStateChanges === "function") {
    const last = new Map<number, string>();
    try {
      keep(
        input.RegisterForControllerStateChanges((states: unknown) => {
          if (!Array.isArray(states)) return;
          for (const s of states) {
            const index = Number(s?.unControllerIndex ?? 0);
            const buttons = String(s?.ulButtons ?? "0");
            const before = last.get(index);
            last.set(index, buttons);
            if (buttons !== "0" && buttons !== before) {
              cb(`controller ${index} button`);
              return;
            }
          }
        }),
      );
    } catch {
      /* not available in this Steam version */
    }
  }

  // Reports button events; the shape differs between Steam versions:
  // an array of messages, or (index, button, pressed).
  if (typeof input?.RegisterForControllerInputMessages === "function") {
    try {
      keep(
        input.RegisterForControllerInputMessages((...args: unknown[]) => {
          const first = args[0];
          if (Array.isArray(first)) {
            if (first.some((m: any) => m?.bS === true || m?.bPressed === true)) cb("controller input");
          } else if (args[2] === true) {
            cb(`controller ${Number(first)} button ${Number(args[1])}`);
          }
        }),
      );
    } catch {
      /* not available in this Steam version */
    }
  }

  return () => {
    for (const u of unregisters) {
      try {
        u();
      } catch {
        /* ignore */
      }
    }
  };
}

/**
 * Calls `cb` with the name of the device Steam is streaming to (Steam Link,
 * Remote Play), or "" when nothing is streaming: once straight away, then on
 * every change. Returns an unregister function. Same API as Gaugeshift uses.
 */
export function onStreamChanged(cb: (client: string) => void): () => void {
  const remotePlay = typeof SteamClient === "undefined" ? undefined : SteamClient?.RemotePlay;
  if (typeof remotePlay?.RegisterForSettingsChanges !== "function") return () => {};
  let handle: any;
  try {
    handle = remotePlay.RegisterForSettingsChanges((s: any) => {
      cb(typeof s?.strStreamingClientName === "string" ? s.strStreamingClientName : "");
    });
  } catch {
    return () => {};
  }
  return () => {
    try {
      handle?.unregister?.();
    } catch {
      /* ignore */
    }
  };
}

/** Calls `fn` at most once per `ms`. */
export function throttle<A extends unknown[]>(fn: (...args: A) => void, ms: number, now = () => Date.now()) {
  let last = -Infinity;
  return (...args: A) => {
    const t = now();
    if (t - last < ms) return;
    last = t;
    fn(...args);
  };
}
