/**
 * emailpicker.tsx
 *
 * The email selection UI for the indexing flow, it lets  the user pick a folder then choose their selection method for selecting emails:
 * all, most recent N, or specific from listed folder. Selected IDs are lifted up to IndexManager for ingestion.
 */

import { useMemo, useState } from "react";
import type { Folder, GraphMessage } from "../ingest/types";


type SelectionMethod = "" | "ALL" | "RECENT" | "SPECIFIC";

function truncate(s: string, n: number) {
  if (!s) return "";
  return s.length <= n ? s : s.slice(0, n) + "…";
}


export function EmailPicker(props: {
  token_ok: boolean;
  folders: Folder[];
  email_folder_id: string;
  set_email_folder_id: (v: string) => void;
  on_folder_changed: (folderId: string) => Promise<void>;
  ensure_loaded_for_specific: () => Promise<void>;
  messages_filter: string;
  set_messages_filter: (v: string) => void;
  messages: GraphMessage[];
  messages_next_link: string | null;
  on_load_more: () => Promise<void>;
  selected_email_ids: Set<string>;
  toggle_email: (id: string) => void;
  clear_selection: () => void;
  filtered_messages: GraphMessage[];
  selected_count: number;
  is_large: boolean;
  large_warning_text: string;
  on_select_all: () => Promise<void>;
  on_select_most_recent: (n: number) => Promise<void>;
}) {
  const [method, setMethod] = useState<SelectionMethod>("");
  const [recent_n_input, setRecentNInput] = useState<string>("200");

  // clamp to 1-5000, default to 200 if input is invalid
  const recent_n = useMemo(() => {
    const n = Number(recent_n_input);
    if (!Number.isFinite(n) || n <= 0) return 200;
    return Math.max(1, Math.min(5000, Math.floor(n)));
  }, [recent_n_input]);

  const folder_label = useMemo(() => {
    const f = props.folders.find((x) => x.id === props.email_folder_id);
    return f?.displayName || "";
  }, [props.folders, props.email_folder_id]);

  const has_folder = !!props.email_folder_id;
  const has_selection = props.selected_count > 0;

  async function on_folder_change(folderId: string) {
    props.set_email_folder_id(folderId);
    props.clear_selection();
    props.set_messages_filter("");
    setRecentNInput("200");
    setMethod("");
    await props.on_folder_changed(folderId);
  }

  async function on_method_change(next: SelectionMethod) {
    setMethod(next);
    props.clear_selection();
    props.set_messages_filter("");
    if (next === "SPECIFIC") {
      // trigger a lazy load so the list is ready by the time the user sees it
      await props.ensure_loaded_for_specific();
    }
  }

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
      <div>
        <div className="op-label">Step 1 · Folder</div>
        <select
          className="op-select"
          value={props.email_folder_id}
          onChange={(e) => on_folder_change(e.target.value)}
          disabled={!props.token_ok}
        >
          <option value="">Select a folder…</option>
          {props.folders.map((f) => (
            <option key={f.id} value={f.id}>
              {f.displayName}
              {typeof f.totalItemCount === "number" ? ` (${f.totalItemCount})` : ""}
            </option>
          ))}
        </select>
      </div>

      {has_folder ? (
        <>
          <div>
            <div className="op-label">Step 2 · Method</div>
            <select
              className="op-select"
              value={method}
              onChange={(e) => on_method_change(e.target.value as SelectionMethod)}
              disabled={!props.token_ok}
            >
              <option value="">Choose a method…</option>
              <option value="ALL">Select all</option>
              <option value="RECENT">Select most recent</option>
              <option value="SPECIFIC">Select specific</option>
            </select>
          </div>

          {method === "ALL" ? (
            <div className="op-methodPanel">
              <div className="op-muted">Select every email in {folder_label || "this folder"}.</div>
              <div className="op-row" style={{ marginTop: 10 }}>
                <button
                  className="op-btn op-btnPrimary"
                  onClick={props.on_select_all}
                  disabled={!props.token_ok}
                >
                  Select all
                </button>
              </div>
            </div>
          ) : null}

          {method === "RECENT" ? (
            <div className="op-methodPanel">
              <div className="op-label" style={{ marginBottom: 8 }}>How many?</div>
              <div className="op-row" style={{ alignItems: "stretch" }}>
                <input
                  className="op-input"
                  value={recent_n_input}
                  onChange={(e) => setRecentNInput(e.target.value)}
                  inputMode="numeric"
                  aria-label="Number of emails"
                  style={{ width: 120 }}
                  disabled={!props.token_ok}
                />
                <button
                  className="op-btn op-btnPrimary"
                  onClick={() => props.on_select_most_recent(recent_n)}
                  disabled={!props.token_ok}
                >
                  Select
                </button>
              </div>
            </div>
          ) : null}

          {method === "SPECIFIC" ? (
            <div className="op-methodPanel" style={{ gap: 10 }}>
              <div>
                <input
                  className="op-input"
                  value={props.messages_filter}
                  onChange={(e) => props.set_messages_filter(e.target.value)}
                  placeholder="Filter emails…"
                />
              </div>

              <div className="op-list">
                <div className="op-listScroll">
                  {!props.filtered_messages.length ? (
                    <div className="op-item">
                      <div className="op-muted">No emails found.</div>
                    </div>
                  ) : (
                    props.filtered_messages.map((m) => {
                      const from = m.from?.emailAddress?.address || "";
                      const checked = props.selected_email_ids.has(m.id);
                      return (
                        <div
                          key={m.id}
                          className="op-item"
                          style={{ cursor: "pointer" }}
                          onClick={() => props.toggle_email(m.id)}
                        >
                          <div className="op-itemRow">
                            <input
                              type="checkbox"
                              checked={checked}
                              onChange={() => props.toggle_email(m.id)}
                              onClick={(e) => e.stopPropagation()}
                              style={{ marginTop: 2, accentColor: "var(--accent)" }}
                            />
                            <div className="op-itemMain">
                              <div className="op-itemTitle">
                                {truncate(m.subject || "(no subject)", 72)}
                              </div>
                              <div className="op-itemMeta">
                                {truncate(from, 32)} · {truncate(m.receivedDateTime || "", 22)}
                              </div>
                              {m.bodyPreview ? (
                                <div className="op-itemPreview">
                                  {truncate(m.bodyPreview, 96)}
                                </div>
                              ) : null}
                            </div>
                          </div>
                        </div>
                      );
                    })
                  )}
                </div>
              </div>

              {props.messages_next_link ? (
                <button
                  className="op-btn"
                  style={{ width: "100%" }}
                  onClick={props.on_load_more}
                  disabled={!props.token_ok}
                >
                  Load more
                </button>
              ) : null}
            </div>
          ) : null}

          {has_selection ? (
            <>
              <div className="op-selectionSummary">
                <span className="op-selectionCount">{props.selected_count}</span>
                <span className="op-selectionLabel">
                  {props.selected_count === 1 ? "email selected" : "emails selected"}
                </span>
                <button
                  className="op-linkBtn"
                  style={{ marginLeft: "auto", fontSize: 12 }}
                  onClick={props.clear_selection}
                >
                  Clear
                </button>
              </div>

              {props.is_large ? (
                <div className="op-banner op-bannerWarn">
                  <div className="op-bannerTitle">Large selection</div>
                  <div className="op-bannerText">{props.large_warning_text}</div>
                </div>
              ) : null}
            </>
          ) : null}
        </>
      ) : null}
    </div>
  );
}