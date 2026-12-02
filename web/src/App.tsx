import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";

import * as api from "./api";
import { AccountMenu } from "./components/AccountMenu";
import { ChatList } from "./components/ChatList";
import { ChatThread } from "./components/ChatThread";
import { ConfirmationBar } from "./components/ConfirmationBar";
import { EmptyState } from "./components/SamplePrompts";
import { SettingsMenu } from "./components/SettingsMenu";
import {
  IconAlert, IconPanel, IconPlug, IconSend, IconShield,
} from "./icons";
import { useTheme } from "./useTheme";
import type {
  ChatSummary, Member, Meta, Resource, SessionConfig, SessionState,
} from "./types";

const COLLAPSE_KEY = "cc_nav_collapsed";

export default function App() {
  const [state, setState] = useState<SessionState | null>(null);
  const [meta, setMeta] = useState<Meta | null>(null);
  const [members, setMembers] = useState<Member[]>([]);
  const [resources, setResources] = useState<Resource[]>([]);
  const [chats, setChats] = useState<ChatSummary[]>([]);
  const [busy, setBusy] = useState(false);
  const [draft, setDraft] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [theme, toggleTheme] = useTheme();
  const [collapsed, setCollapsed] = useState(
    () => localStorage.getItem(COLLAPSE_KEY) === "1",
  );

  const scroller = useRef<HTMLDivElement>(null);
  const box = useRef<HTMLTextAreaElement>(null);

  const adopt = useCallback((s: SessionState) => {
    setState(s);
    if (s.meta) setMeta(s.meta);
  }, []);

  const refreshChats = useCallback(async () => {
    try { setChats(await api.fetchChats()); } catch { /* sidebar only */ }
  }, []);

  useEffect(() => {
    localStorage.setItem(COLLAPSE_KEY, collapsed ? "1" : "0");
  }, [collapsed]);

  // ---- boot -------------------------------------------------------------
  useEffect(() => {
    (async () => {
      try {
        adopt(await api.openSession());
        setMembers(await api.fetchMembers());
        setResources(await api.fetchResources());
        void refreshChats();
      } catch (e) {
        setError(e instanceof Error ? e.message : String(e));
      }
    })();
  }, [adopt, refreshChats]);

  // keep the newest turn in view
  useLayoutEffect(() => {
    const el = scroller.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [state?.history.length, state?.session_id, busy, state?.pending]);

  // ---- one path for every message, including yes / no -------------------
  const send = useCallback(async (text: string) => {
    if (!state || busy) return;
    setError(null);
    setBusy(true);
    setState({
      ...state,
      history: [...state.history, { role: "user", text }],
      pending: null,
    });
    try {
      const out = await api.sendMessage(text);
      adopt(out.state);
      void refreshChats();
    } catch (e) {
      if (e instanceof api.ApiError && e.status === 404) {
        setError("That conversation is gone — starting a new one.");
        adopt(await api.createSession());
      } else {
        setError(e instanceof Error ? e.message : String(e));
        setState(state);
      }
    } finally {
      setBusy(false);
      box.current?.focus();
    }
  }, [state, busy, adopt, refreshChats]);

  /** Provider, iteration cap and the gate: applied to the current chat,
   *  which carries on. */
  const changeConfig = useCallback(async (patch: Partial<SessionConfig>) => {
    if (!state || busy) return;
    setBusy(true);
    try {
      adopt(await api.patchConfig(patch));
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally { setBusy(false); }
  }, [state, busy, adopt]);

  /** Switching member starts a new chat and leaves the old one in the list. */
  const changeMember = useCallback(async (member_id: string) => {
    if (busy) return;
    setBusy(true);
    try {
      adopt(await api.createSession({ member_id }));
      void refreshChats();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally { setBusy(false); }
  }, [busy, adopt, refreshChats]);

  const onNewChat = useCallback(async () => {
    setBusy(true);
    try {
      adopt(await api.createSession());
      void refreshChats();
    } finally { setBusy(false); }
  }, [adopt, refreshChats]);

  const onOpenChat = useCallback(async (id: string) => {
    setBusy(true);
    setError(null);
    try {
      adopt(await api.openChat(id));
    } catch {
      setError("That conversation could not be opened.");
      void refreshChats();
    } finally { setBusy(false); }
  }, [adopt, refreshChats]);

  const onDeleteChat = useCallback(async (id: string) => {
    try {
      await api.deleteChat(id);
      if (state?.session_id === id) {
        api.forgetSession();
        adopt(await api.createSession());
      }
      void refreshChats();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }, [state?.session_id, adopt, refreshChats]);

  const submit = () => {
    const text = draft.trim();
    if (!text || busy) return;
    setDraft("");
    if (box.current) box.current.style.height = "auto";
    void send(text);
  };

  // ---- gates ------------------------------------------------------------
  if (error && !state) {
    return (
      <div className="boot">
        <div style={{ maxWidth: "28rem", padding: "0 1.5rem" }}>
          <div className="alert alert-err">
            <IconPlug size={15} />
            <span>
              <strong>Cannot reach the API.</strong> {error}
              <br />
              Start it with <code>uvicorn api.main:app --reload --port 8000</code>
            </span>
          </div>
        </div>
      </div>
    );
  }
  if (!state) {
    return (
      <div className="boot">
        <div className="boot-inner"><span className="spinner" /> starting…</div>
      </div>
    );
  }

  const { config, pending, history, provider_error } = state;
  const memberName =
    members.find((m) => m.member_id === config.member_id)?.name
    ?? state.member_name;

  return (
    <div className={`app${collapsed ? " is-collapsed" : ""}`}>
      {/* ------------------------------------------- conversation history */}
      <aside className="sidebar">
        <div className="brand">
          <div className="brand-mark">CC</div>
          <div style={{ minWidth: 0 }}>
            <div className="brand-name">Cobalt Creek</div>
            <div className="brand-tag">Front desk assistant</div>
          </div>
        </div>

        <ChatList
          chats={chats} activeId={state.session_id} busy={busy}
          onNew={onNewChat} onOpen={onOpenChat} onDelete={onDeleteChat}
        />
      </aside>

      {/* ---------------------------------------------------------- main */}
      <main className="main">
        <header className="topbar">
          <button
            className="btn btn-ghost btn-icon"
            onClick={() => setCollapsed(!collapsed)}
            aria-label={collapsed ? "Show conversations" : "Hide conversations"}
            title={collapsed ? "Show conversations" : "Hide conversations"}
          >
            <IconPanel size={16} />
          </button>

          <div>
            <div className="topbar-title">Front desk</div>
            <div className="topbar-sub">Booking &amp; billing · Case Study 89</div>
          </div>

          <div className="topbar-actions">
            {!config.require_confirm && (
              <span className="pill pill-warn" title="Side effects run unconfirmed">
                <IconShield size={12} /> gate off
              </span>
            )}
            <SettingsMenu
              config={config} resources={resources} theme={theme} busy={busy}
              onChange={changeConfig} onToggleTheme={toggleTheme}
            />
            <AccountMenu
              members={members} memberId={config.member_id}
              memberName={memberName} busy={busy} onPick={changeMember}
            />
          </div>
        </header>

        <div className="scroller" ref={scroller}>
          <div className={`column${history.length === 0 ? " is-hero" : ""}`}>
            {history.length === 0 ? (
              <EmptyState busy={busy} onPick={send} />
            ) : (
              <ChatThread
                history={history}
                sideEffectTools={meta?.side_effect_tools ?? []}
                busy={busy}
              />
            )}

            {pending && !busy && (
              <ConfirmationBar
                pending={pending} busy={busy} onAnswer={send}
                currencySymbol={meta?.currency_symbol ?? ""}
              />
            )}

            {provider_error && (
              <div className="alert alert-err">
                <IconAlert size={14} />
                <span>Falling back to mock — {provider_error}</span>
              </div>
            )}
            {error && (
              <div className="alert alert-err">
                <IconAlert size={14} /><span>{error}</span>
              </div>
            )}
          </div>
        </div>

        <div className="dock">
          <div className="dock-inner">
            <div className={`composer${pending ? " is-gate" : ""}`}>
              <textarea
                ref={box} rows={1} value={draft} disabled={busy} autoFocus
                placeholder={
                  pending
                    ? "Type yes or no to confirm…"
                    : "Message the front desk…"
                }
                onChange={(e) => {
                  setDraft(e.target.value);
                  e.target.style.height = "auto";
                  e.target.style.height = `${Math.min(e.target.scrollHeight, 144)}px`;
                }}
                onKeyDown={(e) => {
                  if (e.key === "Enter" && !e.shiftKey) {
                    e.preventDefault();
                    submit();
                  }
                }}
              />
              <button
                className="send" onClick={submit}
                disabled={busy || !draft.trim()} aria-label="Send message"
              >
                <IconSend size={16} />
              </button>
            </div>

            <div className="under-dock">
              <select
                className="mini-select"
                value={config.provider}
                disabled={busy}
                aria-label="Model provider"
                onChange={(e) => changeConfig({ provider: e.target.value })}
              >
                {(meta?.providers ?? ["groq", "gemini", "mock"]).map((p) => (
                  <option key={p} value={p}>{p}</option>
                ))}
              </select>
              <span className="under-note mono">{config.active_model}</span>
              <span className="sep">·</span>
              <span className="under-note">
                {config.require_confirm
                  ? "confirms before acting"
                  : "confirmation disabled"}
              </span>
            </div>
          </div>
        </div>
      </main>
    </div>
  );
}
