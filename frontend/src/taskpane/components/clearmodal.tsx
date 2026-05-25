/**
 * clearmodal.tsx
 *
 * The modal content for clearing the local index, it has two options: wipe everything, or remove a specific import run.
 * Ingestion history is loaded from the backend when the modal opens so the dropdown is populated with items, the destructive button
 * is disabled until the consent box is checked to avoid accidental wiping.
 */

import { useEffect, useState } from "react";
import { list_ingestions, type IngestionInfo } from "../../api/backend";


function fmt_short_dt(iso: string): string {
  try {
    const [datePart, timePartRaw] = iso.split("T");
    const [_, mm, dd] = datePart.split("-");
    const hhmm = (timePartRaw || "").slice(0, 5);
    if (!dd || !mm) return iso;
    return `${dd}/${mm} ${hhmm}`;
  } catch {
    return iso;
  }
}

function normalize_mode(mode: string): string {
  const m = (mode || "").toUpperCase();
  if (m === "FOLDERS") return "Folders";
  if (m === "EMAILS") return "Emails";
  if (m) return m[0] + m.slice(1).toLowerCase();
  return "Unknown";
}

/** Build the label shown in the import run dropdown. */
function option_label(ing: IngestionInfo): string {
  const dt = fmt_short_dt(ing.created_at || "");
  const mode = normalize_mode(ing.mode || "");
  const count = Number(ing.email_count || 0);
  return `${dt} · ${mode} · ${count} emails`;
}


export function ClearModal(props: {
  open: boolean;
  onClose: () => void;
  onConfirm: (args: { mode: "ALL" | "ONE"; ingestion_id?: string }) => Promise<void>;
  confirm_checked: boolean;
  set_confirm_checked: (v: boolean) => void;
  token_ok: boolean;
  access_token: string;
  busy_text?: string;
  error_text?: string;
}) {
  const [mode, setMode] = useState<"ALL" | "ONE">("ALL");
  const [ingestions, setIngestions] = useState<IngestionInfo[]>([]);
  const [selected_ingestion_id, setSelectedIngestionId] = useState<string>("");

  // fetch ingestion history each time the modal opens
  useEffect(() => {
    if (!props.open) return;
    (async () => {
      try {
        const res = await list_ingestions(null, 50);
        const arr = (res.ingestions || []) as IngestionInfo[];
        setIngestions(arr);
        if (!selected_ingestion_id && arr.length) {
          setSelectedIngestionId(arr[0].ingestion_id);
        }
      } catch {
        // non-fatal, the dropdown just stays empty
      }
    })();
  }, [props.open]);

  const hasIngestions = ingestions.length > 0;

  if (!props.open) return null;

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
      {props.busy_text ? (
        <div className="op-muted" style={{ fontSize: 12 }}>
          {props.busy_text}
        </div>
      ) : null}

      {props.error_text ? (
        <div className="op-banner op-bannerDanger">
          <div className="op-bannerTitle">Error</div>
          <div className="op-bannerText">{props.error_text}</div>
        </div>
      ) : null}

      <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
        <label className="op-clearOption">
          <input
            type="radio"
            name="clearMode"
            checked={mode === "ALL"}
            onChange={() => setMode("ALL")}
            style={{ accentColor: "var(--accent)" }}
          />
          <div>
            <div style={{ fontWeight: 600, fontSize: 13 }}>Clear entire index</div>
          </div>
        </label>

        {/* dimmed if there's no history to pick from */}
        <label
          className="op-clearOption"
          style={{ opacity: hasIngestions ? 1 : 0.45 }}
        >
          <input
            type="radio"
            name="clearMode"
            checked={mode === "ONE"}
            disabled={!hasIngestions}
            onChange={() => setMode("ONE")}
            style={{ accentColor: "var(--accent)" }}
          />
          <div>
            <div style={{ fontWeight: 600, fontSize: 13 }}>Clear a specific import</div>
          </div>
        </label>
      </div>

      {mode === "ONE" && hasIngestions ? (
        <div>
          <div className="op-label">Select import run</div>
          <select
            className="op-select"
            value={selected_ingestion_id}
            onChange={(e) => setSelectedIngestionId(e.target.value)}
          >
            {ingestions.map((ing) => (
              <option key={ing.ingestion_id} value={ing.ingestion_id}>
                {option_label(ing)}
              </option>
            ))}
          </select>
        </div>
      ) : null}

      <div className="op-confirmBox">
        <label className="op-confirmLabel">
          <input
            type="checkbox"
            checked={props.confirm_checked}
            onChange={(e) => props.set_confirm_checked(e.target.checked)}
            style={{ accentColor: "var(--warning)" }}
          />
          <span>I understand this cannot be undone</span>
        </label>
      </div>

      <div className="op-row" style={{ justifyContent: "space-between", marginTop: 4 }}>
        <button className="op-btn" onClick={props.onClose}>
          Cancel
        </button>

        <button
          className="op-btn op-btnDanger"
          disabled={
            !props.confirm_checked ||
            (mode === "ONE" && (!hasIngestions || !selected_ingestion_id))
          }
          onClick={() =>
            props.onConfirm(
              mode === "ALL"
                ? { mode: "ALL" }
                : { mode: "ONE", ingestion_id: selected_ingestion_id }
            )
          }
        >
          Clear storage
        </button>
      </div>
    </div>
  );
}