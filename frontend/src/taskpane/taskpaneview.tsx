/**
 * taskpaneview.tsx
 *
 * The root component for the task pane, it owns all top-level states from auth, screen, index-status, folder list,
 * everything flows down from here via props.
 * Three screens define the main interaction:
 * 1st: SIGNIN - first load or after sign-out
 * 2nd: INDEX - the ingestion wizrd, also shown if the index is empty.
 * 3rd: CHAT - question / answering, falls back to index if there are no current emails indexed.
 *
 * On mount: wait for Office.js, try silent token acquisition, load index status
 * and folders if a token exists. If not, stay on SIGNIN.
 */

import { useEffect, useState } from "react";
import "./styles.css";

import {
  sign_in_interactive,
  try_get_access_token_silent,
  get_signed_in_user,
  sign_out,
} from "../auth/token";
import { get_folders, get_index_status, type IndexStatus } from "../api/backend";

import { IndexManager } from "./components/indexmanager";
import { ChatPane } from "./components/chatpane";
import { clear_chat_storage } from "./chat/storage";
import { WelcomeSignIn } from "./components/welcomesignin";
import { officeReady } from "../taskpane/office-init";

// Office.js comes in via script tag in the manifest
declare const Office: any;

type Screen = "SIGNIN" | "CHAT" | "INDEX";

type Folder = {
  id: string;
  displayName: string;
  totalItemCount?: number;
};


export default function TaskPaneView() {
  const [screen, setScreen] = useState<Screen>("SIGNIN");
  const [busy, setBusy] = useState<string>("");
  const [error, setError] = useState<string>("");
  const [error_details, setErrorDetails] = useState<string>("");

  function set_error(msg: string, details: string = "") {
    setError(msg);
    setErrorDetails(details);
  }

  const [token_ok, setTokenOk] = useState(false);
  const [access_token, setAccessToken] = useState<string>("");
  const [user_label, setUserLabel] = useState<string>("");

  const [index_status, setIndexStatus] = useState<IndexStatus | null>(null);
  const [folders, setFolders] = useState<Folder[]>([]);

  // drives Chat tab visibility and auto-redirect to INDEX
  const index_exists = (index_status?.indexed_count || 0) > 0;


  // resize the Office pane whenever screen or key state changes / some issues sidebars are fixed size?
  useEffect(() => {
    function resizeTaskPane() {
      if (typeof Office !== "undefined" && Office.context?.ui) {
        try {
          const height = Math.max(
            document.body.scrollHeight,
            document.body.offsetHeight,
            document.documentElement.clientHeight,
            document.documentElement.scrollHeight,
            document.documentElement.offsetHeight
          );
          Office.context.ui.resizeTo(800, height + 20);
          console.log("Resized task pane to:", height + 20);
        } catch (e) {
          console.error("Resize failed:", e);
        }
      }
    }

    setTimeout(resizeTaskPane, 150); // small delay lets the layout settle first (avoids buggy loadup)
    const observer = new ResizeObserver(() => resizeTaskPane());
    observer.observe(document.body);
    return () => observer.disconnect();
  }, [screen, token_ok, index_status]);


  // runs once on mount, tries to restore a session silently before showing sign-in
  useEffect(() => {
    let mounted = true;

    async function initializeApp() {
      set_error("");
      setBusy("");

      try {
        await officeReady();
        if (!mounted) return;

        const token = await try_get_access_token_silent();
        if (!mounted) return;

        if (!token) {
          // nothing cached, user needs to sign in
          setTokenOk(false);
          setAccessToken("");
          setUserLabel("");
          setIndexStatus(null);
          setFolders([]);
          setScreen("SIGNIN");
          return;
        }

        setTokenOk(true);
        setAccessToken(token);

        const who = await get_signed_in_user();
        setUserLabel(who?.username || who?.name || "");

        await refresh_index_status(null, { autoNavigate: true });
        await refresh_folders(token);
      } catch (e: any) {
        if (!mounted) return;
        setTokenOk(false);
        setAccessToken("");
        setUserLabel("");
        setIndexStatus(null);
        setFolders([]);
        setScreen("SIGNIN");
        set_error("Initialization failed. Please sign in again.", String(e?.message || e));
      }
    }

    initializeApp();
    return () => { mounted = false; };
  }, []);


  /**
   * Fetch index status and figure out where to navigate.
   * Empty index always goes to INDEX. nextPreferredScreen takes priority if
   * the index exists. autoNavigate handles the SIGNIN to CHAT transition on restore.
   */
  async function refresh_index_status(
    nextPreferredScreen: Screen | null = null,
    opts: { autoNavigate?: boolean } = { autoNavigate: true }
  ) {
    const st = (await get_index_status()) as IndexStatus;
    setIndexStatus(st);

    const exists = (st?.indexed_count || 0) > 0;

    if (!exists) {
      setScreen("INDEX");
      return;
    }

    if (nextPreferredScreen) {
      setScreen(nextPreferredScreen);
      return;
    }

    if (opts.autoNavigate && screen === "SIGNIN") {
      setScreen("CHAT");
    }
  }

  /** Pull folders for the picker in IndexManager. */
  async function refresh_folders(token: string) {
    const data = await get_folders(token);
    setFolders((data.folders || []) as Folder[]);
  }

  // called after ingest or clear, deliberately no auto-navigate so the wizard
  // can control its own step transitions
  async function on_index_changed() {
    await refresh_index_status(null, { autoNavigate: false });
  }

  async function sign_in_clicked() {
    set_error("");
    setBusy("Signing in…");

    try {
      const token = await sign_in_interactive();
      setTokenOk(true);
      setAccessToken(token);

      const who = await get_signed_in_user();
      setUserLabel(who?.username || who?.name || "");

      await refresh_index_status(null, { autoNavigate: true });
      await refresh_folders(token);
    } catch (e: any) {
      setTokenOk(false);
      setAccessToken("");
      setUserLabel("");
      setIndexStatus(null);
      setFolders([]);
      setScreen("SIGNIN");
      set_error("Sign in failed. Please try again.", String(e?.message || e));
    } finally {
      setBusy("");
    }
  }

  async function sign_out_clicked() {
    set_error("");
    setBusy("Signing out…");
    try {
      await sign_out();
      setTokenOk(false);
      setAccessToken("");
      setUserLabel("");
      setIndexStatus(null);
      setFolders([]);
      clear_chat_storage(); // wipe local chat so next user starts fresh
      setScreen("SIGNIN");
    } catch (e: any) {
      set_error("Sign out failed.", String(e?.message || e));
    } finally {
      setBusy("");
    }
  }


  function render_error() {
    if (!error) return null;
    return (
      <div className="op-banner op-bannerDanger" style={{ marginTop: 10 }}>
        <div className="op-bannerTitle">Something went wrong</div>
        <div className="op-bannerText">{error}</div>
        {error_details ? (
          <details style={{ marginTop: 8 }}>
            <summary style={{ cursor: "pointer", fontSize: 12 }}>Show details</summary>
            <pre style={{ whiteSpace: "pre-wrap", marginTop: 8, fontSize: 12 }}>
              {error_details}
            </pre>
          </details>
        ) : null}
      </div>
    );
  }

  // not shown on SIGNIN since that screen has its own layout
  // Chat tab stays greyed out until something is indexed
  function render_header() {
    if (screen === "SIGNIN") return null;

    return (
      <div className="op-header">
        <div className="op-headerRow">
          {token_ok ? (
            <div className="op-headerNav" style={{ width: "100%" }}>
              <button
                className={`op-navTab${screen === "CHAT" ? " op-navTabActive" : ""}`}
                onClick={() => setScreen("CHAT")}
                disabled={!index_exists}
              >
                Chat
              </button>
              <button
                className={`op-navTab${screen === "INDEX" ? " op-navTabActive" : ""}`}
                onClick={() => setScreen("INDEX")}
              >
                Emails
              </button>
              {busy ? (
                <span className="op-muted" style={{ fontSize: 11, marginLeft: 6 }}>
                  {busy}
                </span>
              ) : null}
              <button
                className="op-navSignOut"
                onClick={() => sign_out_clicked()}
                title={user_label || "Sign out"}
              >
                Sign out
              </button>
            </div>
          ) : null}
        </div>
        {render_error()}
      </div>
    );
  }

  function render_signin() {
    return (
      <WelcomeSignIn
        onSignIn={() => sign_in_clicked()}
        error={error}
        error_details={error_details}
      />
    );
  }

  function render_index_screen() {
    return (
      <IndexManager
        token_ok={token_ok}
        access_token={access_token}
        folders={folders}
        index_status={index_status}
        onIndexChanged={on_index_changed}
        onNavigate={(to) => setScreen(to)}
      />
    );
  }

  // if nothing is indexed drop back to INDEX, shouldn't normally be reachable
  // but good to guard against it
  function render_chat_screen() {
    if (!index_exists) return render_index_screen();

    return (
      <div className="op-fit" style={{ height: "100%" }}>
        <ChatPane
          token_ok={token_ok}
          access_token={access_token}
          index_exists={index_exists}
          index_count={index_status?.indexed_count || 0}
          index_last_updated={index_status?.last_updated || null}
        />
      </div>
    );
  }

  return (
    <div className="op-app">
      {render_header()}
      <div className="op-body">
        {screen === "SIGNIN" && render_signin()}
        {screen === "INDEX" && render_index_screen()}
        {screen === "CHAT" && render_chat_screen()}
      </div>
    </div>
  );
}