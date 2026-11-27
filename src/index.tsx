import { ButtonItem, DropdownItem, PanelSection, PanelSectionRow, ToggleField, staticClasses } from "@decky/ui";
import { definePlugin } from "@decky/api";
import { useEffect, useState } from "react";
import { FaTv } from "react-icons/fa";
import { actions, connect, store } from "./host";
import {
  OVERRIDE_OPTIONS,
  Override,
  SettingKey,
  ViewState,
  cecdText,
  clock,
  sourceDetail,
  statusText,
  streamText,
  wakeDetail,
  wakeTitle,
} from "./view";

const small = { fontSize: "12px", lineHeight: "16px" } as const;
const faint = { ...small, opacity: 0.6 } as const;

function Toggle(props: { v: ViewState; k: SettingKey; label: string; description?: string; disabled?: boolean }) {
  return (
    <PanelSectionRow>
      <ToggleField
        label={props.label}
        description={props.description}
        checked={props.v.config[props.k]}
        disabled={props.disabled}
        onChange={(value) => actions.setSetting(props.k, value)}
      />
    </PanelSectionRow>
  );
}

function Content() {
  const [v, setV] = useState<ViewState | null>(store.view);
  const [busy, setBusy] = useState(false);
  useEffect(() => store.subscribe(setV), []);
  useEffect(() => {
    void actions.refresh();
  }, []);

  if (!v) {
    return (
      <PanelSection>
        <PanelSectionRow>
          <div style={small}>Starting…</div>
        </PanelSectionRow>
      </PanelSection>
    );
  }

  const busyRun = (fn: () => Promise<unknown>) => async () => {
    setBusy(true);
    try {
      await fn();
    } finally {
      setBusy(false);
    }
  };
  const off = !v.config.enabled;
  const w = v.lastWake;

  return (
    <>
      {v.warnings.length > 0 && (
        <PanelSection>
          {v.warnings.map((warning) => (
            <PanelSectionRow key={warning.kind}>
              <div style={{ ...small, color: "#ffb347" }}>⚠ {warning.message}</div>
            </PanelSectionRow>
          ))}
        </PanelSection>
      )}

      <PanelSection title="Sharing the TV">
        <Toggle
          v={v}
          k="keepAddress4Free"
          label="Keep address 4 free"
          description="Registers the Steam Machine as a recording device (CEC address 1), so an Apple TV or other player can't lose its address and its remote keeps switching the TV."
        />
      </PanelSection>

      <PanelSection title="Streaming">
        <Toggle
          v={v}
          k="streamGuard"
          label="Leave the TV alone while streaming"
          description="While Steam Link or Remote Play is streaming from this machine, don't turn the TV on or switch its input, even when the stream's controller presses the Steam button."
        />
        <PanelSectionRow>
          <div style={faint}>{streamText(v)}</div>
        </PanelSectionRow>
      </PanelSection>

      <PanelSection title="Wake guard">
        <Toggle
          v={v}
          k="enabled"
          label="Leave the TV alone after network wakes"
          description="When Wake-on-LAN or a stream wakes this machine, don't turn the TV on or switch its input."
        />
        <PanelSectionRow>
          <div style={{ ...small, padding: "4px 0" }}>
            <div>{statusText(v)}</div>
            {v.lastRelease && (
              <div style={{ opacity: 0.6 }}>
                HDMI-CEC restored {clock(v.lastRelease.time)}: {v.lastRelease.why}
              </div>
            )}
          </div>
        </PanelSectionRow>
        {v.state === "blocking" && (
          <PanelSectionRow>
            <ButtonItem layout="below" disabled={busy} onClick={busyRun(actions.releaseNow)}>
              Restore HDMI-CEC and wake the TV
            </ButtonItem>
          </PanelSectionRow>
        )}
      </PanelSection>

      <PanelSection title="Wake guard: last wake">
        {!w && (
          <PanelSectionRow>
            <div style={{ ...small, opacity: 0.8 }}>
              Put the machine to sleep and wake it once, and what woke it will show up here.
            </div>
          </PanelSectionRow>
        )}
        {w && (
          <PanelSectionRow>
            <div style={{ ...small, padding: "4px 0" }}>
              <div>{wakeTitle(w)}</div>
              <div style={{ opacity: 0.6 }}>{wakeDetail(w, v.config.unknownWakeBlocks)}</div>
            </div>
          </PanelSectionRow>
        )}
        {w?.sources.map((s) => (
          <PanelSectionRow key={s.name}>
            <DropdownItem
              layout="below"
              menuLabel={`What ${s.name} means`}
              label={s.name}
              description={sourceDetail(s)}
              rgOptions={OVERRIDE_OPTIONS}
              selectedOption={s.override}
              onChange={(o) => actions.setSourceOverride(s.name, o.data as Override)}
            />
          </PanelSectionRow>
        ))}
        {w && w.sources.length === 0 && (
          <PanelSectionRow>
            <div style={faint}>No wakeup counter moved during that sleep.</div>
          </PanelSectionRow>
        )}
      </PanelSection>

      <PanelSection title="Wake guard: wake the TV again when…">
        <Toggle
          v={v}
          k="releaseOnButton"
          label="A button is pressed"
          disabled={off}
          description="Controllers, keyboards, mice and the TV remote. Remote Play input doesn't count."
        />
        <Toggle v={v} k="releaseOnNewDevice" label="A controller connects" disabled={off} />
        <Toggle
          v={v}
          k="releaseOnSteamInput"
          label="Steam sees controller input"
          disabled={off}
          description="Needed for Steam controllers. Turn off if streamed input wakes the TV."
        />
        <Toggle
          v={v}
          k="wakeTvOnRelease"
          label="Then turn the TV on"
          disabled={off}
          description="Otherwise HDMI-CEC is only restored."
        />
      </PanelSection>

      <PanelSection title="Wake guard: advanced">
        <Toggle
          v={v}
          k="armBeforeSleep"
          label="Block before sleeping"
          disabled={off}
          description="Safest timing: block first, then allow on wakes a person caused."
        />
        <Toggle v={v} k="unknownWakeBlocks" label="Leave the TV alone if unsure" disabled={off} />
        <Toggle
          v={v}
          k="pauseCecd"
          label="Also pause cecd"
          disabled={off}
          description="If the TV still switches input after a network wake. The TV remote won't work while paused."
        />
        <PanelSectionRow>
          <ButtonItem layout="below" disabled={busy} onClick={busyRun(actions.testGuard)}>
            Test the block
          </ButtonItem>
        </PanelSectionRow>
        <PanelSectionRow>
          <ButtonItem
            layout="below"
            disabled={busy || off || v.state === "blocking"}
            onClick={busyRun(actions.simulateNetworkWake)}
          >
            Act as if woken by the network
          </ButtonItem>
        </PanelSectionRow>
        <PanelSectionRow>
          <ButtonItem layout="below" disabled={busy} onClick={busyRun(actions.wakeTvNow)}>
            Wake the TV now
          </ButtonItem>
        </PanelSectionRow>
        <PanelSectionRow>
          <div style={faint}>
            {cecdText(v)} · block {v.guardInstalled ? "on" : "off"} · sleep hook {v.sleepHook ? "on" : "off"}
          </div>
        </PanelSectionRow>
      </PanelSection>
    </>
  );
}

export default definePlugin(() => {
  const disconnect = connect();
  return {
    name: "CEC Assist",
    titleView: <div className={staticClasses.Title}>CEC Assist</div>,
    content: <Content />,
    icon: <FaTv />,
    onDismount() {
      disconnect();
    },
  };
});
