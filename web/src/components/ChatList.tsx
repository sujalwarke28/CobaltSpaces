import { IconPlus, IconTrash } from "../icons";
import type { ChatSummary } from "../types";

/** Past conversations, newest first. They are stored server-side in
 *  cobalt_chats.db, so they survive a reload and a server restart. */
export function ChatList({
  chats, activeId, busy, onNew, onOpen, onDelete,
}: {
  chats: ChatSummary[];
  activeId: string | null;
  busy: boolean;
  onNew: () => void;
  onOpen: (id: string) => void;
  onDelete: (id: string) => void;
}) {
  return (
    <>
      <button className="chat-new" disabled={busy} onClick={onNew}>
        <IconPlus size={15} /> New chat
      </button>

      <div className="menu-label" style={{ padding: "2px 10px 6px" }}>
        Recent
      </div>

      {chats.length === 0 ? (
        <div className="empty-line" style={{ padding: "4px 10px" }}>
          No conversations yet.
        </div>
      ) : (
        <div className="chat-list">
          {chats.map((c) => (
            <div
              key={c.id}
              className={`chat-item${c.id === activeId ? " is-active" : ""}`}
              onClick={() => c.id !== activeId && onOpen(c.id)}
              role="button"
              tabIndex={0}
              onKeyDown={(e) => {
                if (e.key === "Enter" && c.id !== activeId) onOpen(c.id);
              }}
            >
              <span className="chat-title">{c.title}</span>
              <button
                className="chat-del"
                aria-label={`Delete chat: ${c.title}`}
                onClick={(e) => { e.stopPropagation(); onDelete(c.id); }}
              >
                <IconTrash size={13} />
              </button>
            </div>
          ))}
        </div>
      )}
    </>
  );
}
