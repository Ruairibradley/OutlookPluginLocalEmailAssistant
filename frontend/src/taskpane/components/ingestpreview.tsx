/**
 * ingestpreview.tsx
 *
 * The consent and review screen before indexing starts, crucial for acknowledging the storage of email content on local device.
 * Shows the email count, a consent checkbox, and an acknowledgement for large selectons also (linear download time). Start is blocked until
 * all required boxes are ticked.
 */

import type { IngestMode } from "../ingest/types";


export function IngestPreview(props: {
  ingest_mode: IngestMode;
  approx_total: number;
  folder_limit: number;
  is_large: boolean;
  large_warning_text: string;
  consent_bullets: string[];
  consent_checked: boolean;
  set_consent_checked: (v: boolean) => void;
  large_ack_checked: boolean;
  set_large_ack_checked: (v: boolean) => void;
  error_text?: string;
  onBack: () => void;
  onStart: () => void;
}) {
  return (
    <div className="op-fit">
      <div style={{ marginBottom: 10 }}>
        <div className="op-cardTitle">Review</div>
      </div>

      <div className="op-fitBody" style={{ display: "flex", flexDirection: "column", gap: 10 }}>
        <div className="op-selectionSummary op-selectionSummaryLarge">
          <span className="op-selectionCount" style={{ fontSize: 28 }}>
            {props.approx_total}
          </span>
          <span className="op-selectionLabel">
            {props.approx_total === 1 ? "email" : "emails"} ready to index
          </span>
        </div>

        <div className="op-banner op-bannerStrong">
          <div className="op-bannerTitle">Consent</div>
          <div className="op-bannerText" style={{ marginBottom: 10 }}>
            The selected email text will be stored locally on this device for search and question
            answering. Nothing is uploaded by this tool to a remote server.
          </div>
          <label className="op-clearOption">
            <input
              type="checkbox"
              checked={props.consent_checked}
              onChange={(e) => props.set_consent_checked(e.target.checked)}
              style={{ accentColor: "var(--accent)" }}
            />
            <span style={{ fontSize: 13 }}>
              I agree to local storage and indexing of the selected emails
            </span>
          </label>
        </div>

        {/* large selections get an extra checkbox so the user knows it will take increased time */}
        {props.is_large ? (
          <div className="op-banner op-bannerWarn">
            <div className="op-bannerTitle">Large selection</div>
            <div className="op-bannerText">{props.large_warning_text}</div>
            <div style={{ marginTop: 10 }}>
              <label className="op-clearOption">
                <input
                  type="checkbox"
                  checked={props.large_ack_checked}
                  onChange={(e) => props.set_large_ack_checked(e.target.checked)}
                  style={{ accentColor: "var(--warning)" }}
                />
                <span style={{ fontSize: 13 }}>I understand this may take several minutes</span>
              </label>
            </div>
          </div>
        ) : null}

        {props.error_text ? (
          <div className="op-banner op-bannerDanger">
            <div className="op-bannerTitle">Error</div>
            <div className="op-bannerText">{props.error_text}</div>
          </div>
        ) : null}
      </div>

      <div className="op-row" style={{ justifyContent: "space-between", marginTop: 12 }}>
        <button className="op-btn" onClick={props.onBack}>
          ← Back
        </button>
        <button
          className="op-btn op-btnPrimary"
          disabled={!props.consent_checked || (props.is_large && !props.large_ack_checked)}
          onClick={props.onStart}
        >
          Start indexing
        </button>
      </div>
    </div>
  );
}