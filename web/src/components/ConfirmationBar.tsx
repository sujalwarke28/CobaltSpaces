import { IconCheck, IconHand, IconX } from "../icons";
import type { PendingAction } from "../types";

/** The Task 3 gate.
 *
 *  Both buttons post the literal strings "yes" / "no" through the ordinary
 *  message endpoint -- the same thing app.py did with handle("yes"). There is
 *  no privileged approve call, so classify_consent() in cobalt/agent.py stays
 *  the only code that decides what counts as consent. */

/** preview details carry paid_from_credits / added_to_dues as bare numbers,
 *  so format them here with the server's currency symbol. */
function money(n: number, symbol: string): string {
  return `${symbol}${n.toLocaleString(undefined, {
    minimumFractionDigits: 2, maximumFractionDigits: 2,
  })}`;
}

/** Turn the preview's details into a few readable chips. The keys differ per
 *  tool (see preview_action in cobalt/tools.py), so pick per tool. */
function chips(
  pending: PendingAction, sym: string,
): { k: string; v: string; tone?: string }[] {
  const d = (pending.preview?.details ?? {}) as Record<string, unknown>;
  const s = (key: string) => (d[key] == null ? null : String(d[key]));
  const out: { k: string; v: string; tone?: string }[] = [];

  switch (pending.tool) {
    case "book_resource": {
      const price = s("price_formatted");
      const credits = Number(d.paid_from_credits ?? 0);
      const dues = Number(d.added_to_dues ?? 0);
      if (price) out.push({ k: "Price", v: price, tone: "pill-brand" });
      if (credits > 0) out.push({ k: "From credits", v: money(credits, sym) });
      if (dues > 0) out.push({ k: "To dues", v: money(dues, sym), tone: "pill-warn" });
      const when = [s("date"), s("start") && `${s("start")}–${s("end")}`]
        .filter(Boolean).join(" · ");
      if (when) out.push({ k: "When", v: when });
      break;
    }
    case "cancel_booking": {
      const refund = s("refund_formatted");
      if (refund) {
        out.push({ k: "Refund", v: `${refund} (${s("refund_percent")}%)`,
                   tone: Number(d.refund_amount ?? 0) > 0 ? "pill-ok" : "pill-warn" });
      }
      if (s("hours_notice")) out.push({ k: "Notice", v: `${s("hours_notice")}h` });
      if (s("booking_id")) out.push({ k: "Booking", v: s("booking_id")! });
      break;
    }
    case "send_invoice": {
      if (s("month")) out.push({ k: "Month", v: s("month")!, tone: "pill-brand" });
      if (s("line_count")) out.push({ k: "Lines", v: s("line_count")! });
      if (s("charges_formatted")) out.push({ k: "Charges", v: s("charges_formatted")! });
      if (s("to_email")) out.push({ k: "To", v: s("to_email")! });
      break;
    }
  }
  return out;
}

export function ConfirmationBar({
  pending, busy, currencySymbol, onAnswer,
}: {
  pending: PendingAction;
  busy: boolean;
  currencySymbol: string;
  onAnswer: (answer: "yes" | "no") => void;
}) {
  const detail = chips(pending, currencySymbol);

  // The agent has already stated the action in the message directly above, so
  // the card shows the numbers and the buttons rather than repeating the
  // sentence. It falls back to the summary when there is nothing to chip.
  return (
    <div className="confirm">
      <div className="confirm-body">
        <div className="confirm-kicker">
          <IconHand size={13} />
          Needs your confirmation
        </div>
        {detail.length === 0 && (
          <div className="confirm-summary">You want me to {pending.summary}?</div>
        )}
        {detail.length > 0 && (
          <div className="confirm-grid" style={{ marginTop: 9 }}>
            {detail.map((c) => (
              <span className={`pill ${c.tone ?? ""}`} key={c.k}>
                {c.k}
                <strong style={{ fontWeight: 650 }}>{c.v}</strong>
              </span>
            ))}
          </div>
        )}
      </div>
      <div className="confirm-foot">
        <button
          className="btn btn-primary" disabled={busy}
          onClick={() => onAnswer("yes")}
        >
          <IconCheck size={14} /> Yes, go ahead
        </button>
        <button className="btn" disabled={busy} onClick={() => onAnswer("no")}>
          <IconX size={14} /> No, cancel
        </button>
        <span className="confirm-hint">or just type yes / no</span>
      </div>
    </div>
  );
}
