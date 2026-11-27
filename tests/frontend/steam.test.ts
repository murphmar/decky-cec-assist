import { afterEach, describe, expect, it, vi } from "vitest";
import { onControllerButton, onStreamChanged, throttle } from "../../src/steam";

const g = globalThis as Record<string, unknown>;

/** A pretend Steam client with just the input APIs CEC Assist uses. */
function fakeSteam(apis: { state?: boolean; messages?: boolean; throws?: boolean } = { state: true, messages: true }) {
  const callbacks: Record<string, (...args: unknown[]) => void> = {};
  const unregister = vi.fn();
  const register = (name: string) => (cb: (...args: unknown[]) => void) => {
    if (apis.throws) throw new Error("not supported");
    callbacks[name] = cb;
    return { unregister };
  };
  const Input: Record<string, unknown> = {};
  if (apis.state) Input.RegisterForControllerStateChanges = register("state");
  if (apis.messages) Input.RegisterForControllerInputMessages = register("messages");
  g.SteamClient = { Input };
  return { callbacks, unregister };
}

afterEach(() => {
  delete g.SteamClient;
});

describe("onControllerButton", () => {
  it("reports a change to a pressed button state", () => {
    const { callbacks } = fakeSteam();
    const cb = vi.fn();
    onControllerButton(cb);
    callbacks.state([{ unControllerIndex: 0, ulButtons: 0 }]);
    expect(cb).not.toHaveBeenCalled();
    callbacks.state([{ unControllerIndex: 0, ulButtons: 4096 }]);
    expect(cb).toHaveBeenCalledWith("controller 0 button");
    // The same held state again isn't a new press.
    callbacks.state([{ unControllerIndex: 0, ulButtons: 4096 }]);
    expect(cb).toHaveBeenCalledTimes(1);
    // 64-bit masks may arrive as BigInt or strings.
    callbacks.state([{ unControllerIndex: 1, ulButtons: 1n << 40n }]);
    expect(cb).toHaveBeenCalledTimes(2);
  });

  it("ignores junk from Steam", () => {
    const { callbacks } = fakeSteam();
    const cb = vi.fn();
    onControllerButton(cb);
    callbacks.state(undefined);
    callbacks.state("nope");
    callbacks.state([null, {}]);
    expect(cb).not.toHaveBeenCalled();
  });

  it("understands both shapes of input messages", () => {
    const { callbacks } = fakeSteam();
    const cb = vi.fn();
    onControllerButton(cb);
    callbacks.messages([{ nA: 1, bS: false }]);
    callbacks.messages(0, 3, false);
    expect(cb).not.toHaveBeenCalled();
    callbacks.messages([{ nA: 1, bS: true }]);
    callbacks.messages([{ bPressed: true }]);
    callbacks.messages(1, 0, true);
    expect(cb).toHaveBeenCalledTimes(3);
    // Which controller and button, to trace a false trigger in the log.
    expect(cb).toHaveBeenLastCalledWith("controller 1 button 0");
  });

  it("unregisters everything, even if Steam throws", () => {
    const { unregister } = fakeSteam();
    unregister.mockImplementationOnce(() => {
      throw new Error("gone");
    });
    const stop = onControllerButton(() => {});
    stop();
    expect(unregister).toHaveBeenCalledTimes(2);
  });

  it("copes with missing or failing APIs", () => {
    expect(() => onControllerButton(() => {})()).not.toThrow(); // no SteamClient at all
    g.SteamClient = {};
    expect(() => onControllerButton(() => {})()).not.toThrow();
    fakeSteam({ state: true, messages: true, throws: true });
    expect(() => onControllerButton(() => {})()).not.toThrow();
    fakeSteam({ messages: true });
    expect(() => onControllerButton(() => {})()).not.toThrow();
  });
});

describe("throttle", () => {
  it("calls at most once per interval", () => {
    let now = 0;
    const fn = vi.fn();
    const t = throttle(fn, 1000, () => now);
    t("a");
    t("b");
    now = 999;
    t("c");
    now = 1000;
    t("d");
    expect(fn.mock.calls).toEqual([["a"], ["d"]]);
  });

  it("uses the real clock by default", () => {
    const fn = vi.fn();
    const t = throttle(fn, 60_000);
    t();
    t();
    expect(fn).toHaveBeenCalledTimes(1);
  });
});

describe("onStreamChanged", () => {
  it("reports the streaming device, then changes, then unregisters", () => {
    let fire: (s: unknown) => void = () => {};
    const unregister = vi.fn();
    g.SteamClient = {
      RemotePlay: {
        RegisterForSettingsChanges: (cb: (s: unknown) => void) => {
          fire = cb;
          return { unregister };
        },
      },
    };
    const seen: string[] = [];
    const stop = onStreamChanged((c) => seen.push(c));
    fire({ strStreamingClientName: "iPhone" });
    fire({ strStreamingClientName: "" });
    fire({});
    fire(null);
    expect(seen).toEqual(["iPhone", "", "", ""]);
    stop();
    expect(unregister).toHaveBeenCalled();
  });

  it("copes with a missing or failing API", () => {
    expect(() => onStreamChanged(() => {})()).not.toThrow();
    g.SteamClient = { RemotePlay: {} };
    expect(() => onStreamChanged(() => {})()).not.toThrow();
    g.SteamClient = {
      RemotePlay: {
        RegisterForSettingsChanges: () => {
          throw new Error("no");
        },
      },
    };
    expect(() => onStreamChanged(() => {})()).not.toThrow();
    g.SteamClient = {
      RemotePlay: {
        RegisterForSettingsChanges: () => ({
          unregister: () => {
            throw new Error("gone");
          },
        }),
      },
    };
    expect(() => onStreamChanged(() => {})()).not.toThrow();
  });
});
