/**
 * welcomesignin.tsx
 *
 * The first screen the user sees if they aren't signed in already, there is two views:
 * WELCOME: hero, 3-step summary, sign-in button, link to INFO
 * INFO: details for what the add in does and a privacy summary + a tip about being signed into correct account for weblink
 * emails to work correctly as there can be cross account issues.
 *
 * Auth logic all lives in the parent, this just manages its own view state and fires onSignIn when the button is pressed,
 * errors from the parent are shown in the banner with a details section also.
 */

import { useState } from "react";


type View = "WELCOME" | "INFO";


export function WelcomeSignIn(props: {
  onSignIn: () => void;
  error?: string;
  error_details?: string;
}) {
  const [view, setView] = useState<View>("WELCOME");

  if (view === "INFO") {
    return (
      <div className="op-card op-fit">
        <div className="op-cardHeader">
          <div className="op-cardTitle">About this add-in</div>
          <button className="op-btn" onClick={() => setView("WELCOME")}>
            ← Back
          </button>
        </div>

        <div className="op-cardBody op-fitBody">
          <div className="op-banner op-bannerStrong">
            <div className="op-bannerTitle">What it does</div>
            <div className="op-bannerText">
              AGP Mail Assistant lets you search and question your Outlook emails
              using AI — entirely on this device. Select the emails you want to
              index, then ask questions in plain English and get answers with
              direct links back to the source emails.
            </div>
          </div>

          <div className="op-spacer" />

          <div className="op-banner op-bannerStrong">
            <div className="op-bannerTitle">Privacy &amp; data</div>
            <div className="op-bannerText">
              <ul style={{ margin: "6px 0 0 18px", paddingRight: 4 }}>
                <li style={{ marginBottom: 4 }}>
                  All processing and storage happens locally on this device — no email
                  content is sent to any external server.
                </li>
                <li style={{ marginBottom: 4 }}>
                  Sign-in uses your existing Microsoft account. The add-in requests
                  read-only access to the emails you choose to index.
                </li>
                <li>
                  You can clear the local index at any time from the Emails screen.
                </li>
              </ul>
            </div>
          </div>

          <div className="op-spacer" />

          {/* explicitly mention this fix to user as it isn't obvious why the error occurs */}
          <div className="op-banner op-bannerStrong">
            <div className="op-bannerTitle">Tip — if source emails won't open</div>
            <div className="op-bannerText">
              Clicking <strong>Open</strong> on a source email opens it in Outlook
              on the web. If the link fails, make sure you are signed into the same
              mailbox in your browser. This is a browser security restriction, not
              an add-in issue.
            </div>
          </div>
        </div>
      </div>
    );
  }

  return (
    <div className="op-card op-fit">
      <div className="op-welcomeHero">
        <div className="op-welcomeTitle">Welcome To The AGP Mail Assistant</div>
        <div className="op-welcomeSubtitle">Private, local AI search for your Outlook emails</div>
      </div>

      <div className="op-cardBody op-fitBody">
        <div className="op-banner op-bannerStrong">
          <div className="op-bannerTitle">Get started in 3 steps</div>
          <div className="op-bannerText">
            <ol className="op-stepList">
              <li><strong>Sign in</strong> with your Microsoft account</li>
              <li><strong>Choose emails</strong> you want to make searchable</li>
              <li><strong>Ask questions</strong> and explore your inbox</li>
            </ol>
          </div>
        </div>

        <div className="op-spacer" />

        <div className="op-welcomeActions">
          <button
            className="op-btn op-btnPrimary op-btnFull"
            onClick={props.onSignIn}
          >
            Sign in with Microsoft
          </button>
          <button className="op-linkBtn" onClick={() => setView("INFO")} type="button">
            How does this work?
          </button>
        </div>

        {/* error_details hidden in a collapsible - save space and more details available if the user wants */}
        {props.error ? (
          <>
            <div className="op-spacer" />
            <div className="op-banner op-bannerDanger">
              <div className="op-bannerTitle">Sign-in issue</div>
              <div className="op-bannerText">{props.error}</div>
              {props.error_details ? (
                <details style={{ marginTop: 8 }}>
                  <summary style={{ cursor: "pointer", fontSize: 12 }}>Show details</summary>
                  <pre style={{ whiteSpace: "pre-wrap", marginTop: 8, fontSize: 12 }}>
                    {props.error_details}
                  </pre>
                </details>
              ) : null}
            </div>
          </>
        ) : null}
      </div>
    </div>
  );
}