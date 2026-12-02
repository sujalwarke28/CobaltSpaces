import { useState } from "react";

import { IconCheck, IconChevronDown } from "../icons";
import type { Member } from "../types";

/** The signed-in member, top right. Switching member starts a fresh thread:
 *  the system prompt names the member, and the tool layer authorises against
 *  it, so the two must never disagree mid-conversation. */
export function AccountMenu({
  members, memberId, memberName, busy, onPick,
}: {
  members: Member[];
  memberId: string;
  memberName: string;
  busy: boolean;
  onPick: (id: string) => void;
}) {
  const [open, setOpen] = useState(false);

  const initials = memberName.split(/\s+/).filter(Boolean).slice(0, 2)
    .map((w) => w[0]!.toUpperCase()).join("");

  return (
    <div className="menu-wrap">
      <button
        className="account-btn" disabled={busy}
        onClick={() => setOpen(!open)}
        aria-haspopup="menu" aria-expanded={open}
      >
        <span className="account-chip">{initials || "?"}</span>
        <span className="account-name-sm">{memberName}</span>
        <IconChevronDown size={13} style={{ opacity: .6 }} />
      </button>

      {open && (
        <>
          <div className="menu-backdrop" onClick={() => setOpen(false)} />
          <div className="menu" role="menu">
            <div className="menu-label">Signed in as</div>
            {members.map((m) => (
              <button
                key={m.member_id} role="menuitem"
                className={`menu-item${m.member_id === memberId ? " is-on" : ""}`}
                onClick={() => { setOpen(false); onPick(m.member_id); }}
              >
                <span>{m.label}</span>
                {m.member_id === memberId && (
                  <IconCheck size={14} className="tick" />
                )}
              </button>
            ))}
            <div className="menu-sep" />
            <div className="menu-pad help" style={{ marginTop: 0 }}>
              The tool layer refuses to act for anyone else. Switching starts a
              new conversation.
            </div>
          </div>
        </>
      )}
    </div>
  );
}
