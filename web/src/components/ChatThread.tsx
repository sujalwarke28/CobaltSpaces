import { IconBolt, IconClock } from "../icons";
import { Markdown } from "../markdown";
import type { HistoryItem } from "../types";
import { Trace } from "./Trace";

/** User turns are right-aligned bubbles; the assistant answers in the page
 *  itself behind a brand mark, with its activity trace above the text -- you
 *  read what it did, then what it concluded. */
export function ChatThread({
  history, sideEffectTools, busy,
}: { history: HistoryItem[]; sideEffectTools: string[]; busy: boolean }) {
  return (
    <>
      {history.map((msg, i) =>
        msg.role === "user" ? (
          <div className="turn turn-user" key={i}>
            <div className="user-bubble">
              <Markdown text={msg.text} />
            </div>
          </div>
        ) : (
          <div className="turn" key={i}>
            <div className="bot-mark" aria-hidden="true">
              <IconBolt size={15} />
            </div>
            <div className="bot-body">
              {msg.events && msg.events.length > 0 && (
                <Trace events={msg.events} sideEffectTools={sideEffectTools} />
              )}
              <Markdown text={msg.text} />
              {msg.stop === "max_iterations" && (
                <div className="turn-note">
                  <IconClock size={12} />
                  stopped after {msg.iterations} iterations to avoid looping
                </div>
              )}
            </div>
          </div>
        ),
      )}

      {busy && (
        <div className="turn">
          <div className="bot-mark" aria-hidden="true">
            <IconBolt size={15} />
          </div>
          <div className="bot-body">
            <div className="typing"><i /><i /><i /></div>
          </div>
        </div>
      )}
    </>
  );
}
