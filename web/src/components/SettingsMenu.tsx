import { useState } from "react";

import { IconAlert, IconGear, IconMoon, IconSun } from "../icons";
import type { Resource, SessionConfig } from "../types";

/** Everything that used to sit in the left panel: the iteration cap (Task 2),
 *  the confirmation gate (Task 3), the rate card, and the theme. */
export function SettingsMenu({
  config, resources, theme, busy, onChange, onToggleTheme,
}: {
  config: SessionConfig;
  resources: Resource[];
  theme: "light" | "dark";
  busy: boolean;
  onChange: (patch: Partial<SessionConfig>) => void;
  onToggleTheme: () => void;
}) {
  const [open, setOpen] = useState(false);

  return (
    <div className="menu-wrap">
      <button
        className="btn btn-ghost btn-icon"
        onClick={() => setOpen(!open)}
        aria-haspopup="menu" aria-expanded={open} aria-label="Settings"
        title="Settings"
      >
        <IconGear size={16} />
      </button>

      {open && (
        <>
          <div className="menu-backdrop" onClick={() => setOpen(false)} />
          <div className="menu menu-wide" role="menu">
            <div className="menu-label">Agent</div>
            <div className="menu-pad">
              <div className="field" style={{ marginBottom: 14 }}>
                <label htmlFor="iters">
                  Max tool iterations
                  <span className="mono" style={{ float: "right", opacity: .8 }}>
                    {config.max_iters}
                  </span>
                </label>
                <input
                  id="iters" type="range" min={1} max={12}
                  value={config.max_iters} disabled={busy}
                  onChange={(e) => onChange({ max_iters: Number(e.target.value) })}
                />
                <div className="help">A hard bound on the tool-calling loop.</div>
              </div>

              <label className="switch">
                <input
                  type="checkbox" checked={config.require_confirm} disabled={busy}
                  onChange={(e) => onChange({ require_confirm: e.target.checked })}
                />
                <span className="switch-track" />
                <span className="switch-text">Confirm side effects</span>
              </label>
              <div className="help">Turn it off only to see why it matters.</div>

              {!config.require_confirm && (
                <div className="alert alert-warn" style={{ marginBottom: 0 }}>
                  <IconAlert size={14} />
                  <span>
                    Bookings, cancellations and invoices will execute without
                    asking you first.
                  </span>
                </div>
              )}
            </div>

            <div className="menu-sep" />
            <div className="menu-label">Appearance</div>
            <button className="menu-item" onClick={onToggleTheme}>
              {theme === "dark" ? <IconSun size={15} /> : <IconMoon size={15} />}
              {theme === "dark" ? "Light theme" : "Dark theme"}
            </button>

            <div className="menu-sep" />
            <div className="menu-label">Rate card</div>
            <div className="menu-pad">
              {resources.map((r) => (
                <div className="rate" key={r.resource_id}>
                  <div style={{ minWidth: 0 }}>
                    <div className="rate-name">{r.display_name}</div>
                    <div className="rate-cap">
                      seats {r.capacity} · {r.units} unit{r.units === 1 ? "" : "s"}
                    </div>
                  </div>
                  <div className="rate-price">
                    {r.rate_formatted}
                    <span style={{ fontSize: ".7rem", opacity: .7 }}>/hr</span>
                  </div>
                </div>
              ))}
            </div>
          </div>
        </>
      )}
    </div>
  );
}
