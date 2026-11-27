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
  releaseText,
  sourceDetail,
  statusHint,
  statusText,
  wakeDetail,
  wakeTitle,
} from "./view";

const small = { fontSize: "12px", lineHeight: "16px" } as const;
const faint = { ...small, opacity: 0.6 } as const;

// Kept outside the component so the choice survives closing the menu.
let troubleshootingOpen = false;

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

function Troubleshooting(props: { v: ViewState; busy: boolean; run: (fn: () => Promise<unknown>) => () => void }) {
  const { v, busy, run } = props;
  const off = !v.config.enabled;
  const w = v.lastWake;
  return (
    <>
      <PanelSection title="Last wake">
        {!w && (
          <PanelSectionRow>
            <div style={faint}>Sleep and wake the Steam Machine once, and what woke it shows up here.</div>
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
        {w && w.sources.length > 0 && (
          <PanelSectionRow>
            <div style={faint}>If a wake was read wrong, choose what its source means:</div>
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
      </PanelSection>

      <PanelSection title="After a network wake, turn the TV on when…">
        <Toggle
          v={v}
          k="releaseOnButton"
          label="A button is pressed"
          disabled={off}
          description="On a controller, keyboard or the TV remote."
        />
        <Toggle v={v} k="releaseOnNewDevice" label="A controller connects" disabled={off} />
        <Toggle
          v={v}
          k="releaseOnSteamInput"
          label="Steam sees controller input"
          disabled={off}
          description="Needed for Steam controllers. Turn off if another device's input turns the TV on."
        />
      </PanelSection>

      <PanelSection title="More options">
        <Toggle
          v={v}
          k="unknownWakeBlocks"
          label="Leave the TV alone if unsure"
          disabled={off}
          description="When it can't tell what woke the Steam Machine. Otherwise the TV turns on."
        />
        <Toggle
          v={v}
          k="pauseCecd"
          label="Pause HDMI-CEC while leaving the TV alone"
          disabled={off}
          description="Try this if the TV still switches. The TV remote won't control Steam meanwhile."
        />
        <PanelSectionRow>
          <ButtonItem layout="below" disabled={busy} onClick={run(actions.testGuard)}>
            Run self-test
          </ButtonItem>
        </PanelSectionRow>
        <PanelSectionRow>
          <ButtonItem
            layout="below"
            disabled={busy || off || v.state === "blocking"}
            onClick={run(actions.simulateNetworkWake)}
          >
            Act as if woken over the network
          </ButtonItem>
        </PanelSectionRow>
        <PanelSectionRow>
          <ButtonItem layout="below" disabled={busy} onClick={run(actions.wakeTvNow)}>
            Turn the TV on now
          </ButtonItem>
        </PanelSectionRow>
        <PanelSectionRow>
          <div style={faint}>
            {[releaseText(v), cecdText(v)].filter(Boolean).map((line) => (
              <div key={line}>{line}</div>
            ))}
          </div>
        </PanelSectionRow>
      </PanelSection>
    </>
  );
}

function Content() {
  const [v, setV] = useState<ViewState | null>(store.view);
  const [busy, setBusy] = useState(false);
  const [open, setOpen] = useState(troubleshootingOpen);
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

  const run = (fn: () => Promise<unknown>) => async () => {
    setBusy(true);
    try {
      await fn();
    } finally {
      setBusy(false);
    }
  };
  const hint = statusHint(v);

  return (
    <>
      <PanelSection>
        {v.warnings.map((warning) => (
          <PanelSectionRow key={warning.kind}>
            <div style={{ ...small, color: "#ffb347" }}>⚠ {warning.message}</div>
          </PanelSectionRow>
        ))}
        <PanelSectionRow>
          <div style={{ ...small, padding: "4px 0" }}>
            <div>{statusText(v)}</div>
            {hint && <div style={{ opacity: 0.6 }}>{hint}</div>}
          </div>
        </PanelSectionRow>
        {v.state === "blocking" && (
          <PanelSectionRow>
            <ButtonItem layout="below" disabled={busy} onClick={run(actions.releaseNow)}>
              Turn the TV on
            </ButtonItem>
          </PanelSectionRow>
        )}
      </PanelSection>

      <PanelSection title="Settings">
        <Toggle
          v={v}
          k="enabled"
          label="Don't turn on the TV for network wakes"
          description="When a phone or another device wakes the Steam Machine over the network, the TV stays as it is until someone picks up a controller."
        />
        <Toggle
          v={v}
          k="streamGuard"
          label="Don't switch the TV while streaming"
          description="While Steam Link or Remote Play streams from the Steam Machine, the TV stays as it is."
        />
        <Toggle
          v={v}
          k="keepAddress4Free"
          label="Keep other players' remotes working"
          description="Stops the Steam Machine taking an Apple TV's (or other player's) HDMI-CEC spot, so that player's remote can still switch the TV."
        />
      </PanelSection>

      <PanelSection>
        <PanelSectionRow>
          <ButtonItem
            layout="below"
            onClick={() => {
              troubleshootingOpen = !open;
              setOpen(!open);
            }}
          >
            {open ? "Hide troubleshooting" : "Troubleshooting"}
          </ButtonItem>
        </PanelSectionRow>
      </PanelSection>
      {open && <Troubleshooting v={v} busy={busy} run={run} />}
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
