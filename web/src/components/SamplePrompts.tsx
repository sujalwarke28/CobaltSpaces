import {
  IconBolt, IconCalendarPlus, IconCalendarX, IconMail, IconSearch, IconWallet,
} from "../icons";

/** The empty state. Each card says what it exercises, so a first-time reader
 *  learns the agent's shape by clicking rather than by reading the README. */
const SAMPLES = [
  {
    text: "Is the big room free on Friday from 2pm to 4pm?",
    why: "alias, date maths, pricing",
    Icon: IconSearch,
  },
  {
    text: "Book the big room tomorrow",
    why: "asks for what's missing",
    Icon: IconCalendarPlus,
  },
  {
    text: "What's my balance?",
    why: "credits and dues",
    Icon: IconWallet,
  },
  {
    text: "I want to cancel a booking",
    why: "two tools in sequence",
    Icon: IconCalendarX,
  },
  {
    text: "Email me last month's invoice",
    why: "side effect, with a preview",
    Icon: IconMail,
  },
  {
    text: "What is M003's balance?",
    why: "authorisation refusal",
    Icon: IconBolt,
  },
];

export function EmptyState({
  busy, onPick,
}: { busy: boolean; onPick: (text: string) => void }) {
  return (
    <div className="hero">
      <div className="hero-mark"><IconBolt size={24} /></div>
      <h2>How can I help at the front desk?</h2>
      <p>
        I can check availability, book or cancel a room, look up your balance
        and email an invoice. I always confirm before I change anything.
      </p>

      <div className="prompt-grid">
        {SAMPLES.map(({ text, why, Icon }) => (
          <button
            key={text} className="prompt" disabled={busy}
            onClick={() => onPick(text)}
          >
            <span className="prompt-icon"><Icon size={14} /></span>
            <span>
              <span className="prompt-text">{text}</span>
              <span className="prompt-why" style={{ display: "block" }}>{why}</span>
            </span>
          </button>
        ))}
      </div>
    </div>
  );
}
