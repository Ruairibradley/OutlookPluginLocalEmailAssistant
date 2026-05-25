/**
 * backend.ts
 *
 * HTTP client for the local FastAPI backend, all communication goes through this module, backend URL comes from VITE_BACKEND_URL, pointing
 * at the local uvicorn server on https://127.0.0.1:8443. Most endpoints need a Graph delegated access token (obtained via MSAL).
 * The token is forwarded as a Bearer header and passed straight to Graph, the backend never stores it. HTTPS even to localhost because the
 * plugin runs in a secure Office.js context and mixed content HTTP requests get blocked.
 */

// strip trailing slashes so no double slash on path join.
const configuredBase = (import.meta.env.VITE_BACKEND_URL as string) || "";
const backendBase = configuredBase.replace(/\/+$/, "");


/** Core fetch wrapper. Attaches Content-Type, adds Bearer token if provided,
 *  and throws a descriptive error on non-ok responses with the body text included. */
async function backend_fetch(
  path: string,
  accessToken: string | null,
  options: RequestInit = {}
) {
  const url = `${backendBase}${path}`;

  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    ...(options.headers as any || {}),
  };

  if (accessToken) {
    headers.Authorization = `Bearer ${accessToken}`;
  }

  const res = await fetch(url, { ...options, headers });

  if (!res.ok) {
    const text = await res.text();
    throw new Error(`backend ${res.status}: ${text}`);
  }

  return res.json();
}


// Index endpoints, local SQLite + ChromaDB only, no Graph calls here

export type IndexStatus = {
  indexed_count: number;
  last_updated: string | null;
  timestamp: string;
};

export type IngestionInfo = {
  ingestion_id: string;
  created_at: string;
  label: string;
  mode: string;
  email_count: number;
};

/** Fetch current index state. Used on startup to decide whether chat is available. */
export function get_index_status() {
  return backend_fetch("/index/status", null);
}

/** Fetch recent ingestion runs for the index management history screen. */
export function list_ingestions(accessToken: string | null, limit: number = 50) {
  return backend_fetch(
    `/index/ingestions?limit=${encodeURIComponent(String(limit))}`,
    accessToken
  );
}

/** Remove all emails from a specific ingestion run without touching the rest of the index. */
export function clear_ingestion(accessToken: string | null, ingestion_id: string) {
  return backend_fetch("/index/clear_ingestion", accessToken, {
    method: "POST",
    body: JSON.stringify({ ingestion_id }),
  });
}


// Graph API proxy endpoints, backend forwards these using the user's delegated token

export function get_folders(accessToken: string) {
  return backend_fetch("/graph/folders", accessToken);
}

export function get_messages(accessToken: string, folder_id: string, top: number = 25) {
  const q = new URLSearchParams({ folder_id, top: String(top) }).toString();
  return backend_fetch(`/graph/messages?${q}`, accessToken);
}

export type GraphMessagesPage = {
  value?: any[];
  "@odata.nextLink"?: string;
};

/**
 * Fetch a page of messages with cursor-based pagination.
 * Pass next_link to continue from a previous response, or folder_id to start fresh.
 * The backend validates next_link against graph.microsoft.com to prevent SSRF.
 */
export function get_messages_page(
  accessToken: string,
  args: { folder_id?: string; top?: number; next_link?: string }
) {
  const params = new URLSearchParams();
  if (args.folder_id) params.set("folder_id", args.folder_id);
  if (typeof args.top === "number") params.set("top", String(args.top));
  if (args.next_link) params.set("next_link", args.next_link);
  return backend_fetch(`/graph/messages_page?${params.toString()}`, accessToken);
}

/**
 * Fetch a fresh webLink for a message at click time rather than using the stored one.
 * Stored links go stale when emails are moved between folders.
 */
export function get_message_link(accessToken: string, message_id: string) {
  const q = new URLSearchParams({ message_id }).toString();
  return backend_fetch(`/graph/message_link?${q}`, accessToken);
}


// Ingest and query, the core RAG pipeline

/**
 * Send a batch of email IDs to the backend for indexing. The backend fetches
 * full content from Graph, then runs normalisation, chunking, embedding and
 * storage in SQLite and ChromaDB locally.
 */
export function ingest_messages(
  accessToken: string,
  folder_id: string,
  message_ids: string[],
  opts?: {
    ingestion_id?: string;
    ingestion_label?: string;
    ingest_mode?: string;
  }
) {
  return backend_fetch("/ingest", accessToken, {
    method: "POST",
    body: JSON.stringify({
      folder_id,
      message_ids,
      ingestion_id: opts?.ingestion_id,
      ingestion_label: opts?.ingestion_label,
      ingest_mode: opts?.ingest_mode,
    }),
  });
}

/**
 * Ask a question against the local index. Backend runs ANN search, cross-encoder
 * reranking, builds a RAG prompt and generates an answer via Ollama. Returns
 * the answer text and source emails.
 */
export function ask_question(
  accessToken: string,
  question: string,
  n_results: number = 4
) {
  return backend_fetch("/query", accessToken, {
    method: "POST",
    body: JSON.stringify({ question, n_results }),
  });
}

/** Wipe the entire local index, both SQLite and ChromaDB. */
export function clear_index(accessToken: string) {
  return backend_fetch("/clear", accessToken, {
    method: "POST",
    body: JSON.stringify({}),
  });
}