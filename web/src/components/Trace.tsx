import { useState } from "react";

import {
  IconAlert, IconCheck, IconChevron, IconHand, IconLoop, IconPlug, IconX,
  TOOL_ICON,
} from "../icons";
import type { AgentEvent } from "../types";

/** The agent's activity for one turn: every tool call, its arguments, its raw
 *  JSON result, and the confirmation gate. This is the panel that evidences
 *  Tasks 2-4, so it stays open by default -- but it is collapsible, because
 *  once you trust it you want to read the conversation, not the trace. */

function Json({ label, value }: { label: string; value: unknown }) {
  const [open, setOpen] = useState(false);
  return (
    <div>
      <button
        className={`json-toggle${open ? " is-open" : ""}`}
        onClick={() => setOpen(!open)}
        aria-expanded={open}
      >
        <IconChevron size={11} className="chev" />
        {label}
      </button>
      {open && <pre className="json">{JSON.stringify(value, null, 2)}</pre>}
    </div>
  );
}

function fmtArgs(args: Record<string, unknown>): string {
  const inner = Object.entries(args)
    .map(([k, v]) => `${k}: ${typeof v === "string" ? v : JSON.stringify(v)}`)
    .join(", ");
  return inner ? `{ ${inner} }` : "{ }";
}

type Tone = "call" | "ok" | "err" | "warn" | "hold" | "plain";

function Step({
  tone, icon, kind, tool, children,
}: {
  tone: Tone;
  icon: React.ReactNode;
  kind: string;
  tool?: string;
  children?: React.ReactNode;
}) {
  return (
    <div className="step">
      <div className={`step-icon is-${tone}`}>{icon}</div>
      <div className="step-main">
        <div className="step-top">
          <span className="step-kind">{kind}</span>
          {tool && <span className="step-tool">{tool}</span>}
        </div>
        {children}
      </div>
    </div>
  );
}

function OneStep({
  ev, sideEffectTools,
}: { ev: AgentEvent; sideEffectTools: string[] }) {
  const ToolIcon = TOOL_ICON[ev.tool];

  switch (ev.kind) {
    case "tool_call":
      return (
        <Step
          tone="call" kind="call" tool={ev.tool}
          icon={ToolIcon ? <ToolIcon size={13} /> : <IconChevron size={13} />}
        >
          <div className="step-top" style={{ marginTop: 2 }}>
            {sideEffectTools.includes(ev.tool) && (
              <span className="step-tag">side effect</span>
            )}
          </div>
          <div className="step-args">{fmtArgs(ev.args)}</div>
        </Step>
      );

    case "tool_result": {
      const ok = Boolean(ev.result?.ok);
      const code = (ev.result?.error_code as string) ?? "";
      const msg =
        (ev.result?.message as string) ?? (ev.result?.error as string) ?? "";
      return (
        <Step
          tone={ok ? "ok" : "err"}
          kind={ok ? "result" : `error · ${code}`}
          icon={ok ? <IconCheck size={13} /> : <IconAlert size={13} />}
        >
          {msg && <div className="step-msg">{msg}</div>}
          <Json label={`raw result · ${ev.tool}`} value={ev.result} />
        </Step>
      );
    }

    case "confirm_request":
      return (
        <Step
          tone="hold" kind="held for confirmation" tool={ev.tool}
          icon={<IconHand size={13} />}
        >
          <Json label="arguments held" value={ev.args} />
        </Step>
      );

    case "confirm_granted":
      return (
        <Step
          tone="ok" kind="confirmed by user" tool={ev.tool}
          icon={<IconCheck size={13} />}
        />
      );

    case "confirm_declined":
      return (
        <Step tone="plain" kind="declined" icon={<IconX size={13} />}>
          <div className="step-msg">Nothing was changed.</div>
        </Step>
      );

    case "confirm_dropped":
      return (
        <Step tone="warn" kind="held action dropped" icon={<IconX size={13} />}>
          <div className="step-msg">
            The reply was not a clear yes, so the action was discarded.
          </div>
        </Step>
      );

    case "malformed_args":
      return (
        <Step
          tone="warn" kind="malformed args" tool={ev.tool}
          icon={<IconAlert size={13} />}
        >
          <div className="step-msg">{ev.text}</div>
          <Json label="what the model sent" value={ev.result} />
        </Step>
      );

    case "limit_reached":
      return (
        <Step tone="err" kind="iteration cap" icon={<IconLoop size={13} />}>
          <div className="step-msg">{ev.text}</div>
        </Step>
      );

    case "provider_error":
      return (
        <Step tone="err" kind="provider error" icon={<IconPlug size={13} />}>
          <div className="step-msg">{ev.text.slice(0, 240)}</div>
        </Step>
      );

    case "assistant":
      return (
        <Step tone="plain" kind="said" icon={<IconChevron size={13} />}>
          <div className="step-msg">{ev.text}</div>
        </Step>
      );

    default:
      return null;
  }
}

export function Trace({
  events, sideEffectTools,
}: { events: AgentEvent[]; sideEffectTools: string[] }) {
  const [open, setOpen] = useState(true);
  if (events.length === 0) return null;

  const calls = events.filter((e) => e.kind === "tool_call").length;
  const held = events.some((e) => e.kind === "confirm_request");
  const failed = events.some(
    (e) => e.kind === "tool_result" && !e.result?.ok,
  );

  const n = calls || events.length;
  const bits = [`${n} ${n === 1 ? "step" : "steps"}`];
  if (held) bits.push("1 held");
  if (failed) bits.push("1 recovered");

  return (
    <div className="trace">
      <button
        className={`trace-head${open ? " is-open" : ""}`}
        onClick={() => setOpen(!open)}
        aria-expanded={open}
      >
        Agent activity
        <span className="trace-count">· {bits.join(" · ")}</span>
        <IconChevron size={13} className="chev" />
      </button>
      {open && (
        <div className="trace-body">
          {events.map((ev, i) => (
            <OneStep key={i} ev={ev} sideEffectTools={sideEffectTools} />
          ))}
        </div>
      )}
    </div>
  );
}
