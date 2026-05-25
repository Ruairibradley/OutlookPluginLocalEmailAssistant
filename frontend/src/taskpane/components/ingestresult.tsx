/**
 * ingestresult.tsx
 *
 * The terminal screen shown after indexing finishes, there is two outcomes:
 * CANCELLED: shows a warning banner, and presents options to clear storage or try again.
 * COMPLETE: shows a success banner, prompting the user to go to Chat or ingest more emails.
 *
 * onGoChat is optional so this component works in contexts without tab navigation.
 * No local state, everything goes up to the parent via callbacks.
 */


export function IngestResult(props: {
  kind: "CANCELLED" | "COMPLETE";
  summary: string;
  onReturnToSelect: () => void;
  onIndexMore: () => void;
  onOpenClear: () => void;
  onGoChat?: () => void;
}) {
  if (props.kind === "CANCELLED") {
    return (
      <div className="op-fit">
        <div className="op-banner op-bannerWarn">
          <div className="op-bannerTitle">Indexing cancelled</div>
          <div className="op-bannerText">
            {props.summary} Any emails processed before cancellation have been saved.
          </div>
        </div>

        <div className="op-spacer" />

        <div className="op-row" style={{ justifyContent: "space-between", flexWrap: "wrap", gap: 8 }}>
          {/* easy clean up of partial index option for user at cancel stage */}
          <button className="op-btn" onClick={props.onOpenClear}>
            Clear storage
          </button>
          <button className="op-btn op-btnPrimary" onClick={props.onReturnToSelect}>
            Try again
          </button>
        </div>
      </div>
    );
  }

  return (
    <div className="op-fit">
      <div className="op-banner op-bannerStrong">
        <div className="op-bannerTitle">Indexing complete</div>
        <div className="op-bannerText">{props.summary}</div>
        <div className="op-bannerText" style={{ marginTop: 6 }}>
          Your emails are ready to search. Head to Chat to start asking questions.
        </div>
      </div>

      <div className="op-spacer" />

      <div className="op-row" style={{ justifyContent: "flex-end", gap: 8, flexWrap: "wrap" }}>
        <button className="op-btn" onClick={props.onIndexMore}>
          Index more emails
        </button>
        {/* only show this if the parent gave us a navigation callback */}
        {props.onGoChat ? (
          <button className="op-btn op-btnPrimary" onClick={props.onGoChat}>
            Go to Chat →
          </button>
        ) : null}
      </div>
    </div>
  );
}