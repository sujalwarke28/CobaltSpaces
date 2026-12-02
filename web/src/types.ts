/** Mirrors api/serializers.py. The event kinds come from cobalt/agent.py. */

export type EventKind =
  | "assistant"
  | "tool_call"
  | "tool_result"
  | "confirm_request"
  | "confirm_granted"
  | "confirm_declined"
  | "confirm_dropped"
  | "malformed_args"
  | "limit_reached"
  | "provider_error";

export type StopReason =
  | "final"
  | "awaiting_confirmation"
  | "max_iterations"
  | "provider_error";

export interface AgentEvent {
  kind: EventKind;
  text: string;
  tool: string;
  args: Record<string, unknown>;
  result: Record<string, unknown>;
}

export interface PendingAction {
  tool: string;
  args: Record<string, unknown>;
  summary: string;
  preview: Record<string, unknown>;
  asked_at: string;
}

export interface HistoryItem {
  role: "user" | "assistant";
  text: string;
  events?: AgentEvent[];
  stop?: StopReason;
  iterations?: number;
  usage?: Record<string, number>;
}

export interface SessionConfig {
  provider: string;
  model: string;
  member_id: string;
  max_iters: number;
  require_confirm: boolean;
  active_model: string;
}

export interface Meta {
  currency: string;
  currency_symbol: string;
  open_hour: string;
  close_hour: string;
  min_minutes: number;
  providers: string[];
  side_effect_tools: string[];
  tools: string[];
}

export interface ChatSummary {
  id: string;
  title: string;
  member_id: string;
  provider: string;
  updated_at: string;
}

export interface SessionState {
  session_id: string;
  title: string;
  config: SessionConfig;
  provider_error: string | null;
  history: HistoryItem[];
  pending: PendingAction | null;
  member_name: string;
  meta?: Meta;
}

export interface Member {
  member_id: string;
  name: string;
  active: boolean;
  label: string;
}

export interface Resource {
  resource_id: string;
  display_name: string;
  rate_per_hour: number;
  rate_formatted: string;
  capacity: number;
  units: number;
}

export interface UpcomingBooking {
  booking_id: string;
  resource_name: string;
  date: string;
  start: string;
  end: string;
}

export interface Balance {
  ok: boolean;
  error?: string;
  name?: string;
  member_id?: string;
  plan?: string;
  credit_balance_formatted?: string;
  dues_formatted?: string;
  upcoming_bookings?: UpcomingBooking[];
}

export interface ConfigPatch {
  provider?: string;
  model?: string;
  member_id?: string;
  max_iters?: number;
  require_confirm?: boolean;
}
