import type {
  Balance, ChatSummary, ConfigPatch, Member, Resource, SessionState,
} from "./types";

/** The session id is also sent as a header so the app survives a cookie-less
 *  context (Safari private mode, a reverse proxy that strips Set-Cookie). */
const KEY = "cc_session_id";

let sessionId: string | null = localStorage.getItem(KEY);

function headers(): HeadersInit {
  const h: Record<string, string> = { "content-type": "application/json" };
  if (sessionId) h["x-session-id"] = sessionId;
  return h;
}

function remember(state: SessionState): SessionState {
  if (state.session_id && state.session_id !== sessionId) {
    sessionId = state.session_id;
    localStorage.setItem(KEY, sessionId);
  }
  return state;
}

export function forgetSession(): void {
  sessionId = null;
  localStorage.removeItem(KEY);
}

/** Point the client at an existing stored chat. */
export function useSession(id: string): void {
  sessionId = id;
  localStorage.setItem(KEY, id);
}

async function req<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, {
    ...init,
    headers: headers(),
    credentials: "include",
  });
  if (!res.ok) {
    let detail = `${res.status}`;
    try {
      detail = (await res.json()).detail ?? detail;
    } catch { /* non-JSON error body */ }
    throw new ApiError(res.status, String(detail));
  }
  return res.json() as Promise<T>;
}

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

/** Reuse the stored session; create one if it is gone (server restart, TTL). */
export async function openSession(): Promise<SessionState> {
  if (sessionId) {
    try {
      return remember(await req<SessionState>("/api/session"));
    } catch (e) {
      if (!(e instanceof ApiError && e.status === 404)) throw e;
      forgetSession();
    }
  }
  return remember(await req<SessionState>("/api/session", {
    method: "POST", body: JSON.stringify({}),
  }));
}

export async function sendMessage(
  text: string,
): Promise<{ reply: unknown; state: SessionState }> {
  const out = await req<{ reply: unknown; state: SessionState }>(
    "/api/session/message",
    { method: "POST", body: JSON.stringify({ text }) },
  );
  remember(out.state);
  return out;
}

export async function patchConfig(patch: ConfigPatch): Promise<SessionState> {
  return remember(await req<SessionState>("/api/session/config", {
    method: "PATCH", body: JSON.stringify(patch),
  }));
}

export async function newChat(): Promise<SessionState> {
  return remember(await req<SessionState>("/api/session/new", { method: "POST" }));
}

export async function fetchChats(): Promise<ChatSummary[]> {
  return (await req<{ chats: ChatSummary[] }>("/api/chats")).chats;
}

export async function deleteChat(id: string): Promise<void> {
  await req<unknown>(`/api/chats/${encodeURIComponent(id)}`, { method: "DELETE" });
}

/** Always creates a brand new chat, leaving the current one in the list. */
export async function createSession(patch: ConfigPatch = {}): Promise<SessionState> {
  const out = await req<SessionState>("/api/session", {
    method: "POST", body: JSON.stringify(patch),
  });
  return remember(out);
}

export async function openChat(id: string): Promise<SessionState> {
  useSession(id);
  return remember(await req<SessionState>("/api/session"));
}

export async function fetchMembers(): Promise<Member[]> {
  return (await req<{ members: Member[] }>("/api/members")).members;
}

export async function fetchResources(): Promise<Resource[]> {
  return (await req<{ resources: Resource[] }>("/api/resources")).resources;
}

export async function fetchBalance(memberId: string): Promise<Balance> {
  return req<Balance>(`/api/balance?member_id=${encodeURIComponent(memberId)}`);
}

export async function resetDatabase(): Promise<void> {
  await req<unknown>("/api/admin/reset-db", { method: "POST" });
  forgetSession();
}
