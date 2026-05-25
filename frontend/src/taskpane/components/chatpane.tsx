/**
 * chatpane.tsx
 *
 * The main chat UI, it renders the conversation, loading animation, collapsible source cards and the composer at the bottom. Chat history
 * persists to localStorage so it will survive page refeshes, sessions older than 1 hour are discarded.
 *
 * The Query flow is as follows: user sends a question, user bubble appended immediately, placeholder assistant bubble added, loading
 * text cycles through stages while the user waits, placeholder patched with the answer and the sources when the response arrives. If the
 * answer looks like a refusal, a friendlier fallback is shown for user experience.
 */

import { useEffect, useRef, useState } from "react";
import { ask_question, get_message_link } from "../../api/backend";
import {
  ChatMsg,
  ChatState,
  CHAT_TTL_MS,
  clear_chat_storage,
  load_chat_from_storage,
  save_chat_to_storage,
  type Source,
} from "../chat/storage";


function truncate(s: string, n: number) {
  if (!s) return "";
  return s.length <= n ? s : s.slice(0, n) + "…";
}

// tries to open the email in the desktop Outlook client via Office.js,
// returns null if the API isn't available or the conversion fails
function try_convert_to_outlook_desktop_url(owaUrl: string): string | null {
  try {
    const w: any = window as any;
    const mailbox = w?.Office?.context?.mailbox;
    const fn = mailbox?.convertToLocalClientUrl;
    if (typeof fn === "function") {
      const localUrl = fn.call(mailbox, owaUrl);
      if (typeof localUrl === "string" && localUrl.length > 0) return localUrl;
    }
  } catch {
    // Office.js not available, fall through to browser
  }
  return null;
}

function make_id(prefix: string): string {
  const c: any = (globalThis as any).crypto;
  if (c?.randomUUID) return `${prefix}_${c.randomUUID()}`;
  return `${prefix}_${Date.now()}_${Math.random().toString(16).slice(2)}`;
}

function format_time(ms: number) {
  const d = new Date(ms);
  const hh = String(d.getHours()).padStart(2, "0");
  const mm = String(d.getMinutes()).padStart(2, "0");
  return `${hh}:${mm}`;
}


export function ChatPane(props: {
  token_ok: boolean;
  access_token: string;
  index_exists: boolean;
  index_count: number;
  index_last_updated?: string | null;
}) {
  const [chat_state, setChatState] = useState<ChatState>("EMPTY");
  const [chat_msgs, setChatMsgs] = useState<ChatMsg[]>([]);
  const [chat_expired_note, setChatExpiredNote] = useState<boolean>(false);
  const [draft, setDraft] = useState<string>("");
  const [sending, setSending] = useState<boolean>(false);

  const transcript_ref = useRef<HTMLDivElement | null>(null);
  const bottom_ref = useRef<HTMLDivElement | null>(null);

  function format_dt_uk(iso: string | null | undefined): string {
    if (!iso) return "—";
    try {
      const [datePart, timePartRaw] = iso.split("T");
      if (!datePart) return iso;
      const [yyyy, mm, dd] = datePart.split("-");
      const timePart = (timePartRaw || "").slice(0, 5);
      if (!yyyy || !mm || !dd) return iso;
      return `${dd}/${mm}/${yyyy} ${timePart || ""}`.trim();
    } catch {
      return iso;
    }
  }

  function scroll_to_bottom() {
    bottom_ref.current?.scrollIntoView({ behavior: "smooth" });
  }

  // restore previous session on mount, or clear if the index no longer exists
  useEffect(() => {
    if (!props.index_exists) {
      setChatMsgs([]);
      setChatState("EMPTY");
      setChatExpiredNote(false);
      return;
    }

    const loaded = load_chat_from_storage(make_id);
    if (!loaded) {
      setChatMsgs([]);
      setChatState("EMPTY");
      setChatExpiredNote(false);
      return;
    }

    const age = Date.now() - loaded.ts_ms;
    if (age <= CHAT_TTL_MS) {
      setChatMsgs(loaded.msgs);
      setChatState(loaded.msgs.length ? "RESTORED" : "EMPTY");
      setChatExpiredNote(false);
    } else {
      // session too old, start fresh and tell the user why
      clear_chat_storage();
      setChatMsgs([]);
      setChatState("EMPTY");
      setChatExpiredNote(true);
    }
  }, [props.index_exists]);

  useEffect(() => {
    scroll_to_bottom();
  }, [chat_msgs]);

  function append_msg(m: ChatMsg) {
    setChatMsgs((prev) => {
      const next = [...prev, m];
      save_chat_to_storage(next);
      return next;
    });
    setChatState("ACTIVE");
  }

  /** Patch an existing message in-place, used to update the loading placeholder. */
  function patch_msg(id: string, patch: Partial<ChatMsg>) {
    setChatMsgs((prev) => {
      const next = prev.map((m) => (m.id === id ? { ...m, ...patch } : m));
      save_chat_to_storage(next);
      return next;
    });
    setChatState("ACTIVE");
  }

  function toggle_sources(id: string) {
    setChatMsgs((prev) => {
      const next = prev.map((m) =>
        m.id === id ? { ...m, sources_open: !m.sources_open } : m
      );
      save_chat_to_storage(next);
      return next;
    });
  }

  function looks_like_unknown_answer(a: string): boolean {
    const s = (a || "").trim().toLowerCase();
    if (!s) return true;
    if (s === "i don't know" || s === "i dont know") return true;
    if (s === "i do not know") return true;
    if (s === "unknown") return true;
    if (s.startsWith("i don't know")) return true;
    if (s.startsWith("i do not know")) return true;
    return false;
  }

  function make_friendly_unknown(q: string): string {
    const cleaned = (q || "").trim();
    return (
      "I couldn't find anything relevant in your indexed emails for that question. " +
      "Try being more specific — for example: who sent it, an approximate date range, " +
      "a keyword from the subject/body, or which folder it might be in.\n\n" +
      `Your question: "${cleaned || "(empty)"}"`
    );
  }

  /**
   * Animates a dots cycle on the placeholder while waiting for the backend.
   * Returns a cleanup function to stop it.
   */
  function start_dots_animation(msgId: string, base: string) {
    let i = 0;
    const frames = ["", ".", "..", "..."];
    patch_msg(msgId, { text: base + frames[0], sources: [] });
    const handle = window.setInterval(() => {
      i = (i + 1) % frames.length;
      patch_msg(msgId, { text: base + frames[i], sources: [] });
    }, 350);
    return () => window.clearInterval(handle);
  }

  async function open_email(message_id: string, fallback_weblink: string) {
    if (!props.token_ok || !props.access_token) {
      window.open(fallback_weblink, "_blank", "noopener,noreferrer");
      return;
    }

    try {
      // fetch a fresh link rather than using the stored one, prevent stored links going stale
      const res = await get_message_link(props.access_token, message_id);
      const fresh = (res.weblink || "") as string;
      const urlToUse = fresh || fallback_weblink;
      const local = try_convert_to_outlook_desktop_url(urlToUse);
      window.open(local || urlToUse, "_blank", "noopener,noreferrer");
    } catch {
      const local = try_convert_to_outlook_desktop_url(fallback_weblink);
      window.open(local || fallback_weblink, "_blank", "noopener,noreferrer");
    }
  }

  async function send() {
    if (!props.token_ok || !props.access_token) {
      alert("Please sign in first.");
      return;
    }
    if (!props.index_exists) {
      alert("Index emails first using Index management.");
      return;
    }

    const q = draft.trim();
    if (!q) return;

    setSending(true);

    const user: ChatMsg = {
      id: make_id("chat"),
      role: "user",
      text: q,
      created_at_ms: Date.now(),
    };
    append_msg(user);
    setDraft("");

    const assistantId = make_id("chat");
    const placeholder: ChatMsg = {
      id: assistantId,
      role: "assistant",
      text: "Searching indexed emails…",
      created_at_ms: Date.now(),
      sources_open: false,
    };
    append_msg(placeholder);

    const t1 = setTimeout(
      () => patch_msg(assistantId, { text: "Reading top matches…", sources: [] }),
      650
    );

    let stopDots: (() => void) | undefined;
    const t2 = setTimeout(() => {
      stopDots = start_dots_animation(assistantId, "Drafting answer");
    }, 1200);

    try {
      const res = await ask_question(props.access_token, q, 4);
      const answer = String(res.answer || "");
      const allSources = (res.sources || []) as Source[];

      if (looks_like_unknown_answer(answer)) {
        patch_msg(assistantId, {
          text: make_friendly_unknown(q),
          sources: [],
          sources_open: false,
        });
      } else {
        patch_msg(assistantId, {
          text: answer || "",
          sources: allSources.slice(0, 3),
          sources_open: false,
        });
      }
    } catch {
      patch_msg(assistantId, { text: "Query failed. Please try again.", sources: [] });
    } finally {
      clearTimeout(t1);
      clearTimeout(t2);
      if (stopDots) stopDots();
      setSending(false);
    }
  }

  return (
    <div className="op-chatShell">
      <div className="op-card op-fit" style={{ flex: 1, minHeight: 0 }}>
        <div className="op-cardHeader">
          <div>
            <div className="op-cardTitle">Chat</div>
            <div className="op-muted">Answers are based only on locally indexed emails.</div>
          </div>
          <button
            className="op-btn op-btnDanger"
            onClick={() => {
              clear_chat_storage();
              setChatMsgs([]);
              setChatState("EMPTY");
              setChatExpiredNote(false);
            }}
            disabled={sending}
            title="Clear local chat history"
          >
            Clear chat
          </button>
        </div>

        <div className="op-cardBody op-fitBody" style={{ padding: 12 }}>
          {!chat_msgs.length ? (
            <div className="op-chatEmpty">
              <div className="op-chatEmptyTitle">
                {chat_expired_note ? "Session expired" : "Ask anything about your emails"}
              </div>
              <div className="op-chatEmptyHint">
                {chat_expired_note
                  ? "Your previous session expired after 1 hour. Start a new question below."
                  : "Try: \"Who emailed me about the project last week?\" or \"Find any invoices from March.\""}
              </div>
            </div>
          ) : (
            <div className="op-chatTranscript" ref={transcript_ref}>
              {/* restored session banner */}
              {chat_state === "RESTORED" ? (
                <div className="op-banner" style={{ marginBottom: 10 }}>
                  <div className="op-bannerTitle">Session restored</div>
                  <div className="op-bannerText">Showing your conversation from the last hour.</div>
                </div>
              ) : null}

              {chat_msgs.map((m) => {
                const isUser = m.role === "user";
                const srcs = (m.sources || []).slice(0, 3);
                return (
                  <div
                    key={m.id}
                    className={`op-bubble ${isUser ? "op-bubbleUser" : "op-bubbleAssistant"}`}
                  >
                    <div className="op-bubbleHeader">
                      <div className="op-bubbleRole">{isUser ? "You" : "AGP Mail Assistant"}</div>
                      <div className="op-bubbleTime">{format_time(m.created_at_ms)}</div>
                    </div>

                    <div className="op-bubbleText">{m.text}</div>

                    {!isUser && srcs.length ? (
                      <>
                        <div
                          className="op-sourcesToggle"
                          onClick={() => toggle_sources(m.id)}
                          role="button"
                          tabIndex={0}
                          onKeyDown={(e) => {
                            if (e.key === "Enter" || e.key === " ") toggle_sources(m.id);
                          }}
                        >
                          {m.sources_open ? "▲ Hide sources" : `▼ View sources (${srcs.length})`}
                        </div>

                        {m.sources_open ? (
                          <div style={{ marginTop: 6 }}>
                            {srcs.map((s) => (
                              <div key={`${m.id}_${s.message_id}`} className="op-sourceRow">
                                <div className="op-sourceTop">
                                  <div style={{ minWidth: 0 }}>
                                    <div className="op-itemTitle">
                                      {truncate(s.subject || "(no subject)", 52)}
                                    </div>
                                    <div className="op-itemMeta">
                                      {truncate(s.sender, 30)} · {truncate(s.received_dt, 26)}
                                    </div>
                                  </div>
                                  <button
                                    className="op-sourceLink"
                                    onClick={() => open_email(s.message_id, s.weblink)}
                                  >
                                    Open ↗
                                  </button>
                                </div>
                              </div>
                            ))}
                          </div>
                        ) : null}
                      </>
                    ) : null}
                  </div>
                );
              })}

              <div ref={bottom_ref} />
            </div>
          )}
        </div>

        <div className="op-chatComposer">
          <textarea
            className="op-textarea"
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            onKeyDown={(e) => {
              // Enter sends, Shift+Enter inserts a newline (UX)
              if (e.key === "Enter" && !e.shiftKey) {
                e.preventDefault();
                if (!sending && draft.trim()) send();
              }
            }}
            rows={2}
            placeholder="Ask a question about your emails…"
            disabled={sending}
          />
          <div className="op-row" style={{ justifyContent: "space-between", marginTop: 8 }}>
            <div className="op-muted" style={{ fontSize: 11 }}>
              {sending
                ? "Searching your emails…"
                : `Updated ${format_dt_uk(props.index_last_updated)}`}
            </div>
            <button
              className="op-btn op-btnPrimary"
              onClick={send}
              disabled={!draft.trim() || sending}
            >
              Send
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}