/**
 * storage.ts
 *
 * The chat history persists via localStorage, it saves and restores the conversation so that the user doenst lose context
 * on page refreshes, sessions older than 1 hour are discarded on load rather than showing stale results from a previous context.
 * Source_open is stripped before saving since its UI state only, and always reset to false on load so sources come back collapsed.
 *
 * The keys used:
 * chat_history: JSON array of ChatMsg objects
 * chat_history_ts: unix timestamp of the last save, used for the TTL check (1 hour discard).
 */


/** EMPTY: no messages yet, ACTIVE: current session, RESTORED: loaded from storage */
export type ChatState = "EMPTY" | "ACTIVE" | "RESTORED";

/** A source email returned by the backend as context for an answer. */
export type Source = {
  message_id: string;  // Graph API message ID, to fetch a fresh weblink
  weblink: string;
  subject: string;
  sender: string;
  received_dt: string; // ISO datetime string from the backend
  snippet: string;
  score?: number;      // retrieval score, only used for debugging
};

export type ChatMsg = {
  id: string;
  role: "user" | "assistant";
  text: string;
  created_at_ms: number;
  sources?: Source[];      // only present on assistant messages
  sources_open?: boolean;  // UI only, not persisted
};


export const CHAT_TTL_MS = 60 * 60 * 1000; // 1 hour
export const LS_CHAT_KEY = "chat_history";
export const LS_CHAT_TS_KEY = "chat_history_ts";


/**
 * Load and validate a stored chat session from localStorage. It returns null on any failure so the caller can fall back to an empty state,
 * TTL check is left to ChatPane rather than done here, keeps this layer simple. source_open reset to false.
 */
export function load_chat_from_storage(
  make_id: (prefix: string) => string
): { msgs: ChatMsg[]; ts_ms: number } | null {
  try {
    const tsRaw = localStorage.getItem(LS_CHAT_TS_KEY);
    const dataRaw = localStorage.getItem(LS_CHAT_KEY);
    if (!tsRaw || !dataRaw) return null;

    const ts_ms = Number(tsRaw);
    if (!Number.isFinite(ts_ms) || ts_ms <= 0) return null;

    const parsed = JSON.parse(dataRaw);
    if (!Array.isArray(parsed)) return null;

    // reconstruct defensively to handle schema drift between add-in versions
    const msgs: ChatMsg[] = parsed
      .filter((m: any) => m && typeof m === "object")
      .map((m: any) => ({
        id: String(m.id || make_id("msg")),
        role: m.role === "assistant" ? "assistant" : "user",
        text: String(m.text || ""),
        created_at_ms: Number(m.created_at_ms || ts_ms),
        sources: Array.isArray(m.sources) ? m.sources : undefined,
        sources_open: false,
      }));

    return { msgs, ts_ms };
  } catch {
    return null;
  }
}

/**
 * Save the current messages to localStorage. Strips sources_open first since
 * it's UI state only. TTL is measured from last activity so the timestamp is
 * updated on every save. Storage failures are silently ignored.
 */
export function save_chat_to_storage(msgs: ChatMsg[]) {
  try {
    const trimmed = msgs.map((m) => ({
      id: m.id,
      role: m.role,
      text: m.text,
      created_at_ms: m.created_at_ms,
      sources: m.sources,
    }));
    localStorage.setItem(LS_CHAT_KEY, JSON.stringify(trimmed));
    localStorage.setItem(LS_CHAT_TS_KEY, String(Date.now()));
  } catch {
    // non-fatal
  }
}

/** Clear all stored chat data. Called on explicit clear or TTL expiry. */
export function clear_chat_storage() {
  try {
    localStorage.removeItem(LS_CHAT_KEY);
    localStorage.removeItem(LS_CHAT_TS_KEY);
  } catch {
    // ignore
  }
}