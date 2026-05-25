/**
 * types.ts
 *
 * The shared types for the ingestion pipeline, used across IndexManager, EmailPicker, runner.ts and ingest components.
 * Data and shapes centralised here for ease of alterations.
 */


/** The Wizard step in IndexManager:
 *  SELECT: choosing emails, PREVIEW: consent screen, RUNNING: in progress,
 *  CANCELLED/COMPLETE: terminal states. */
export type IngestStep = "SELECT" | "PREVIEW" | "RUNNING" | "CANCELLED" | "COMPLETE";


/**
 * How emails are selected for ingestion:
 * EMAILS: user picked specific IDs in EmailPicker, passed straight to the runner.
 * FOLDERS: runner pages through selected folders via Graph API. This mode was
 * removed from the UI but runner.ts still supports it in case it's needed later.
 */
export type IngestMode = "FOLDERS" | "EMAILS";


/**
 * The active phase of a running ingestion, drives the label and progress bar in IngestProgress.
 * FETCHING: collecting IDs from Graph (FOLDERS mode only)
 * STORING: sending batches to the backend
 * INDEXING: visual only, the vector index is already built by this point
 * DONE: run_ingestion is about to return
 */
export type Phase = "FETCHING" | "STORING" | "INDEXING" | "DONE";


/** Mail folder from the Graph API, used to populate the folder picker. */
export type Folder = {
  id: string;              // folder ID used in message fetch requests
  displayName: string;     // shown in the picker dropdown
  totalItemCount?: number; // approximate count, some folders don't return this
};


/**
 * A single message from the Graph API, used in the SPECIFIC selection view.
 * Only the display fields are here, full content is fetched by the backend during ingest.
 */
export type GraphMessage = {
  id: string;
  subject?: string;
  receivedDateTime?: string;
  webLink?: string;
  bodyPreview?: string;
  from?: { emailAddress?: { address?: string } };
};