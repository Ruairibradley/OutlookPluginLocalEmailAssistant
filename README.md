# AGP Mail Assistant

A local, privacy-preserving RAG-based email assistant delivered as a Microsoft Outlook add-in. Emails are fetched from the signed-in user's mailbox via Microsoft Graph, indexed locally with sentence-transformer embeddings into ChromaDB and SQLite, and queried with retrieval-augmented generation through a locally-hosted Ollama LLM. No email content ever leaves the user's machine.

This repository contains the full system (FastAPI backend plus React/TypeScript Outlook add-in), the offline evaluation pipeline, the email corpora used for evaluation, and all derived metric artefacts. The project was completed as a final-year undergraduate dissertation at the University of Sussex in 2026.

## Quick links

- [Prerequisites](#prerequisites)
- [Environment configuration](#environment-configuration)
- [Installation](#installation)
- [Running the system](#running-the-system)
- [Reproducing the evaluation](#reproducing-the-evaluation)
- [Code file mapping](#code-file-mapping)


## How the evaluation is structured

The evaluation has two distinct stages, and the files in this repository are organised around that split. It is worth understanding the split before looking at the file mapping, because several files only make sense in the context of the stage that produced them.

**Stage 1: offline retrieval comparison (BM25 vs dense vs hybrid).** All three retrieval systems are run against pre-built indexes on both corpora using identical parameters. No LLM is involved at this stage. The output is the top-4 retrieved emails per query for each of the six system-and-corpus combinations. From these, the standard retrieval metrics (Recall@1/4, Hit@1/4, MRR, Precision@4) and offline retrieval latency are computed.

**Stage 2: live end-to-end pipeline (hybrid only).** The hybrid system, which is the deployed configuration, is then run through the full live pipeline against the synthetic corpus. The synthetic corpus is ingested through the Outlook add-in, the live `/query` endpoint is hit over HTTPS for all 100 synthetic queries, and the system produces a generated answer with citations for each one. Component-level latency, CPU and memory usage, and refusal flags are captured per query. The generated answers from this stage are what get scored by two human raters for Answer Quality and Citation Fidelity, and what feed into the Gwet's AC2 inter-rater reliability analysis.

So the data flow is:

```
Stage 1 (offline)        run_retrieval.py  ->  runs/{bm25,dense,hybrid}/{corpus}_results.csv
                                            \->  compute_metrics.py  ->  metrics_summary.csv etc.

Stage 2 (live, hybrid)   add-in ingests E001-E050
                         run_live_production.py  ->  runs/live/live_answers.csv
                                                  \-> two human raters score each answer
                                                       ->  primary_rater_scores.csv
                                                       ->  inter_rater_scores.csv
                                                  \-> compute_human_eval.py  ->  human_eval_summary.csv
                                                  \-> generate_figures.py    ->  fig03_latency_breakdown.png
```

The "What the evaluation files are" section below labels each file with the stage it came from.


## Repository layout

```
AI-Microsoft-Outlook-Plugin/
  backend/                    FastAPI and RAG pipeline (Python)
    models/
      schemas.py
    chroma_embedder.py
    chroma_service.py
    cross_encoder_reranker.py
    database.py
    email_processor.py
    embedding_service.py
    graph_client.py
    main.py
    ollama_client.py
    timing_utils.py
    .env                      Backend env, see "Environment configuration"
    certs/                    mkcert localhost certificate goes here
    web/                      Built frontend (created by run.ps1 or npm run build)
  data/
    emails.db                 SQLite metadata store
    chroma/                   ChromaDB persistent vector store
  evaluation/
    core_data/                Inputs: query sets, ground truth, rater scores
    derived_metrics/          Final metric CSVs
    Email_source_files/       The 100 plus 12 email corpora
    figures/                  PNG figures
    indexes/                  Per-corpus ChromaDB and SQLite (built by build_index.py)
    logs/                     Backend evaluation JSONL logs
    runs/                     Raw retrieval outputs and live run logs
    scripts/                  Standalone evaluation scripts
  frontend/
    src/
      api/backend.ts
      auth/msal.ts
      auth/token.ts
      taskpane/
        chat/storage.ts
        components/           chatpane, clearmodal, emailpicker,
                              indexmanager, ingestpreview, ingestprogress,
                              ingestresult, welcomesignin
        ingest/runner.ts
        ingest/types.ts
        ui/primitives.tsx
        office-init.ts
        styles.css
        taskpaneview.tsx
    manifest.xml              Outlook add-in manifest (sideload this)
    .env.local                Frontend env for local dev
    .env.production           Frontend env for the hosted build
  tests/
    test_database.py
    test_email_processor.py
    test_main_helpers.py
  requirements.txt
  run.ps1                     Dev launch script (build frontend, start backend over HTTPS)
  latency_log.jsonl           Created at runtime by the backend
```


## Prerequisites

You need all of the following installed before anything will run.

- **Python 3.11+** with pip
- **Node.js 18+** with npm (for building the add-in)
- **Ollama** running locally on `http://127.0.0.1:11434`. After installing, pull the model used by the system:
  ```
  ollama pull qwen2.5:3b
  ```
- **mkcert** to generate a trusted localhost TLS certificate. Outlook add-ins require HTTPS even in development. The backend expects the certificate files at `backend/certs/localhost+2.pem` and `backend/certs/localhost+2-key.pem`. To generate them:
  ```
  mkcert -install
  mkcert -key-file backend/certs/localhost+2-key.pem -cert-file backend/certs/localhost+2.pem localhost 127.0.0.1 ::1
  ```
- **Microsoft 365 account** (personal or work) with an Outlook mailbox, used to sign in via MSAL and read mail through Microsoft Graph.
- **An Azure App Registration** with the Mail.Read and User.Read delegated permissions. You will need to register your own SPA application in the Azure portal and use its client ID and redirect URI in the frontend environment files (see [Environment configuration](#environment-configuration)).

The full Python dependency list is pinned in `requirements.txt` at the repo root. The most relevant packages are listed below by purpose. Every other entry is a transitive dependency.

| Purpose | Packages |
|---|---|
| Web framework | fastapi, uvicorn, starlette, pydantic |
| Vector store | chromadb |
| Embeddings | sentence-transformers, transformers, tokenizers, torch (CPU), torchvision (CPU), torchaudio (CPU), huggingface-hub, fastembed, onnxruntime, safetensors |
| Lexical retrieval | rank-bm25 |
| LLM client | requests (HTTP to Ollama) |
| Auth | msal, PyJWT, cryptography |
| HTTP and Graph | requests, httpx |
| Storage | Python stdlib `sqlite3` |
| Evaluation and figures | pandas, numpy, scipy, scikit-learn, matplotlib, seaborn |
| Process metrics | psutil |
| Config | python-dotenv |
| Testing | pytest |

The frontend dependencies (React 18, MSAL Browser, Vite, TypeScript, Office.js types) are declared in `frontend/package.json` and installed by `npm install`.


## Environment configuration

There are three env files. Two for the frontend (Vite reads them at build time), one for the backend.

### Backend `.env` (at `backend/.env`)

```
OLLAMA_HOST=http://127.0.0.1:11434
OLLAMA_MODEL=qwen2.5:3b

EMBED_MODEL=BAAI/bge-small-en-v1.5

SQLITE_PATH=./data/emails.db
CHROMA_DIR=./data/chroma

USE_CROSS_ENCODER=1
CROSS_ENCODER_MODEL=cross-encoder/ms-marco-MiniLM-L-6-v2
RETRIEVAL_INTERNAL_K=20
RETRIEVAL_RETURN_K=4
RERANK_TOP_CHUNKS=20

# Optional, defaults to ./evaluation/logs
# EVAL_LOG_DIR=./evaluation/logs
```

These are the values used to produce every result. The hybrid BM25 plus dense fusion is on by default in `email_processor.py` (`USE_HYBRID=1`); set it to `0` in the environment to fall back to dense-only retrieval.

### Frontend `.env.local` (at `frontend/.env.local`)

Replace the client ID with your own Azure App Registration client ID.

```
VITE_MSAL_CLIENT_ID=<your-azure-app-registration-client-id>
VITE_MSAL_AUTHORITY=https://login.microsoftonline.com/consumers
VITE_MSAL_REDIRECT_URI=https://localhost:8443/
VITE_BACKEND_URL=
```

`VITE_BACKEND_URL` is intentionally empty in dev. The frontend is served from the same origin as the backend (the FastAPI server mounts the built `backend/web/` folder), so relative URLs work without configuration.

### Frontend `.env.production` (at `frontend/.env.production`)

For a hosted frontend deployment, set the redirect URI to your own static web app URL and supply your own client ID.

```
VITE_MSAL_CLIENT_ID=<your-azure-app-registration-client-id>
VITE_MSAL_AUTHORITY=https://login.microsoftonline.com/consumers
VITE_MSAL_REDIRECT_URI=<your-hosted-frontend-url>
VITE_BACKEND_URL=https://127.0.0.1:8443
```

The hosted frontend calls the user's local backend at `https://127.0.0.1:8443`. CORS and Private Network Access headers are set in `backend/main.py` to allow this cross-origin loopback call.


## Installation

From the repository root:

```
# 1. Backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1            # PowerShell on Windows
# source .venv/bin/activate              # macOS / Linux
pip install -r requirements.txt

# 2. Frontend
cd frontend
npm install
cd ..

# 3. Ollama model (one time)
ollama pull qwen2.5:3b

# 4. Localhost certificate (one time, see Prerequisites)
mkcert -install
mkcert -key-file backend/certs/localhost+2-key.pem -cert-file backend/certs/localhost+2.pem localhost 127.0.0.1 ::1
```


## Running the system

### Quickest path (Windows, PowerShell)

```
.\run.ps1
```

This builds the frontend into `backend/web/` and starts FastAPI on `https://127.0.0.1:8443`. The backend then serves both the API and the built add-in from the same origin.

If Windows blocks the script with a "not digitally signed" error, this is the Mark of the Web security policy applied to files extracted from a zip or synced from cloud storage. Unblock the script and try again:

```
Unblock-File -Path .\run.ps1
.\run.ps1
```

Or bypass the policy for a single run:

```
PowerShell -ExecutionPolicy Bypass -File .\run.ps1
```

### Manual equivalent

```
# Build the frontend (writes into backend/web)
cd frontend
npm run build
cd ..

# Start the backend
python -m uvicorn backend.main:app `
  --host 127.0.0.1 --port 8443 `
  --ssl-keyfile backend/certs/localhost+2-key.pem `
  --ssl-certfile backend/certs/localhost+2.pem
```

Make sure Ollama is running before starting the backend, otherwise the first `/query` request will fail.

### Sideloading the add-in into Outlook

In Outlook (web or desktop), open the add-in management dialog and upload `frontend/manifest.xml`. The add-in will then appear in the Outlook ribbon as "AGP" and load the task pane from the configured endpoint (your local backend at `https://localhost:8443` or your hosted frontend).


## Using the add-in

Confirmed to work with Chrome and Firefox (untested on Edge):

1. Open Outlook, click on an email, and launch the AGP task pane.
2. Sign in with the Microsoft account whose mailbox you want to index. MSAL handles the OAuth flow and stores the token in browser localStorage. Click Allow if a browser pop-up asks for confirmation.
3. In the index manager, pick the emails you want to index (a folder, a recent batch, or specific messages). The frontend sends the chosen Graph message IDs to the backend, which fetches each message via Graph using the user's delegated token, normalises and chunks it, embeds the chunks with BGE-small, and stores everything in ChromaDB and SQLite locally.
4. Once indexed, ask questions in the chat pane. Each query is embedded, retrieved with BM25 plus dense plus RRF, optionally reranked with a cross-encoder, passed as context to the local Ollama LLM, and returned with inline `[1]`, `[2]` citations linking back to the original emails in OWA.


## Reproducing the evaluation

The order of these steps mirrors the order the evaluation was conducted in. Steps 1 to 4 are Stage 1 (offline retrieval comparison); steps 5 to 9 are Stage 2 (live end-to-end pipeline) and the human evaluation that depends on it.

All evaluation scripts live under `evaluation/scripts/`. They deliberately do not import the backend package. They replicate its retrieval logic directly using the same libraries (`chromadb`, `sentence-transformers`, `rank-bm25`) and the same constants. This avoids a torch and WMI import hang on Windows and means the offline retrieval evaluation can be run without starting the backend or Ollama.

### Stage 1: offline retrieval comparison

#### 1. Parse the Enron corpus (one-time)

```
python evaluation/scripts/parse_enron_emails.py
```

Reads raw Enron files from `evaluation/Email_source_files/enron_emails/original_enron_emails/` and writes cleaned `EN001.txt` to `EN050.txt` into `evaluation/Email_source_files/enron_emails/parsed_emails/`, plus `evaluation/core_data/enron_mapping.csv` recording the original filename for each EN ID. The synthetic corpus (`E001.txt` to `E050.txt`) is already provided under `evaluation/Email_source_files/synthetic_email_files/Core_50_emails/` and does not need parsing.

#### 2. Build evaluation indexes (one per corpus)

```
python evaluation/scripts/build_index.py --corpus synthetic
python evaluation/scripts/build_index.py --corpus enron
# or both at once:
python evaluation/scripts/build_index.py --corpus both
```

Creates a clean ChromaDB collection and SQLite database for each corpus under `evaluation/indexes/synthetic/` and `evaluation/indexes/enron/`. Uses the same chunking parameters and embedding model as the production backend.

#### 3. Run retrieval for every system and corpus combination

```
python evaluation/scripts/run_retrieval.py --corpus synthetic --system bm25
python evaluation/scripts/run_retrieval.py --corpus synthetic --system dense
python evaluation/scripts/run_retrieval.py --corpus synthetic --system hybrid
python evaluation/scripts/run_retrieval.py --corpus enron --system bm25
python evaluation/scripts/run_retrieval.py --corpus enron --system dense
python evaluation/scripts/run_retrieval.py --corpus enron --system hybrid
```

This is the retrieval comparison across the three systems. No LLM is involved. Each invocation writes per-query top-4 results to `evaluation/runs/{system}/{corpus}_results.csv` and appends to `evaluation/runs/retrieval_log.jsonl`.

#### 4. Compute retrieval metrics

```
python evaluation/scripts/compute_metrics.py
```

Reads all six retrieval result files from step 3. Writes the four CSVs under `evaluation/derived_metrics/`: `metrics_summary.csv` (overall retrieval metrics per system and corpus), `metrics_by_cardinality.csv` (the same metrics broken down by query difficulty), `per_query_metrics.csv` (per-query breakdown), and `latency_summary.csv` (offline retrieval latency).

### Stage 2: live end-to-end pipeline (hybrid only)

Stage 2 is what generates the answers that the human raters score. The hybrid system is run through the full pipeline including the LLM. Stage 1 must be complete before this stage is run, and the backend, Ollama and the Outlook add-in must all be running.

#### 5. Live production run

Before running this, ingest the synthetic corpus (E001-E050) through the Outlook add-in. The live evaluation script then hits the running backend's `/query` endpoint over HTTPS for every synthetic query.

```
python evaluation/scripts/run_live_production.py
```

This script is what produces `live_answers.csv`. For each of the 100 synthetic queries it records the generated answer, the retrieved email IDs, the refusal flag, the per-component latency (embedding, vector search, rerank, LLM inference), the wall-clock request time, and CPU and memory readings for the backend and Ollama processes. Outputs:

- `evaluation/runs/live/live_answers.csv`: the per-query record described above. **This is the file that gets human-rated in step 7.**
- `evaluation/runs/live/live_latency_summary.csv`: aggregated mean, median and p95 across all 100 queries plus mean and peak resource usage.
- `evaluation/runs/live/live_log.jsonl`: full per-query trace.

#### 6. Ingestion timing analysis

Independent of the live query run but conducted in the same overall stage: clear the index, re-ingest all 50 synthetic emails through the add-in, and repeat 5 times so `latency_log.jsonl` (at the project root) contains 5 full ingestion runs.

```
python evaluation/scripts/compute_ingestion_stats.py
```

Reads `latency_log.jsonl` from the project root. Writes `evaluation/derived_metrics/ingestion_summary.csv`.

#### 7. Human rating of live answers

This step is done manually, not by a script. Two raters independently score each of the 100 rows in `live_answers.csv` on:

- Answer Quality (AQ) on a 0-2 scale: 0 incorrect, 1 partially correct, 2 fully correct.
- Citation Fidelity (CF) as 0/1: do the cited sources actually support the claims in the answer?

The primary rater's scores are recorded in `evaluation/core_data/primary_rater_scores.csv` and the second rater's in `evaluation/core_data/inter_rater_scores.csv`.

A separate ground-truth validation pass was also conducted: a second annotator was given 40 random queries (20 per corpus), each shown with 5 candidate emails (the primary's ground-truth plus distractors drawn from the non-relevant pool), and asked to mark each as relevant (1) or not (0) without prior knowledge of the primary's labels. The second annotator's labels are in `inter_rater_gt_annotations.csv`, and the primary's original ground-truth selections expanded into the same 200-row format are in `primary_gt_annotations.csv` so the two files can be compared row-by-row.

#### 8. Compute human evaluation metrics

```
python evaluation/scripts/compute_human_eval.py
```

Reads `primary_rater_scores.csv` and `inter_rater_scores.csv`. Computes mean AQ, mean CF, refusal rate, exact agreement, and Gwet's AC2 with 95% confidence intervals. Writes `evaluation/derived_metrics/human_eval_summary.csv`.

```
python evaluation/scripts/compute_gt_alignment.py
```

Reads `primary_gt_annotations.csv` and `inter_rater_gt_annotations.csv`. Computes Gwet's AC2 between the two annotators on the relevance labels themselves, validating the ground truth. Writes `evaluation/derived_metrics/gt_alignment_summary.csv` and `evaluation/derived_metrics/gt_alignemnt_disagreements.csv`.

#### 9. Generate figures

```
python evaluation/scripts/generate_figures.py
```

Reads `metrics_summary.csv` (from Stage 1, step 4) and `live_latency_summary.csv` (from Stage 2, step 5). Writes three PNGs into `evaluation/figures/`:

- `fig01_hit4.png`: Hit@4 by retrieval system and corpus (Stage 1 data).
- `fig02_mrr.png`: MRR by retrieval system and corpus (Stage 1 data).
- `fig03_latency_breakdown.png`: end-to-end live query latency with per-component breakdown (Stage 2 data).

### Backend tests

Independent of the evaluation pipeline. Unit tests for the database layer, email processor and main API helpers live in the top-level `tests/` directory:

```
pytest tests
```


## What the evaluation files are

If you are reading the project for the first time, the `evaluation/` folder can look overwhelming. This section explains in plain English what each file actually is and why it exists. Each file is labelled **[Stage 1]** for offline retrieval comparison or **[Stage 2]** for the live end-to-end pipeline, matching the split described above.

### The two email corpora (in `evaluation/Email_source_files/`)

Used in both stages. The system was tested against two sets of 50 emails each, plus a small extra set used for stress testing.

- **Synthetic corpus** (`synthetic_email_files/Core_50_emails/E001.txt` to `E050.txt`): 50 emails written by the author to give the system a clean, controlled test set. Every email has a known sender, subject and content, so the "right answer" for a given question is always known.
- **Enron corpus** (`enron_emails/parsed_emails/EN001.txt` to `EN050.txt`): 50 real emails taken from the public Enron Email Dataset (Dasovich subset) and cleaned into the same plain-text format as the synthetic ones. This tests the system on messy real-world emails rather than just synthetic ones. The original raw files are kept for traceability under `enron_emails/original_enron_emails/`.
- **Stress corpus** (`synthetic_email_files/12_Stress_emails/SE001.txt` to `SE012.txt`): 12 extra emails designed to break the system on purpose, used for adversarial testing.

### The query sets (in `evaluation/core_data/`)

For each corpus, 100 questions were written that a real user might ask, with the emails containing the answer recorded. Split in the distribution of: 70 single GT, 25 GT2 and 5 GT3 to replicate realistic email query difficulties.

- **`synthetic_queries_w_gt.csv`** [Stage 1 and Stage 2]: 100 questions about the synthetic corpus. "_w_gt_" means "with ground truth", which is just the right answer (a list of email IDs). Each row also has a "cardinality" column saying how many emails contain the answer (some questions need just one email, some need several). These same 100 queries are used in both the offline retrieval comparison (Stage 1) and the live end-to-end run (Stage 2).
- **`enron_queries_w_gt.csv`** [Stage 1]: same idea, 100 questions about the Enron corpus. Used only in Stage 1 because the live evaluation was conducted on the synthetic corpus only.
- **`synthetic_stress_queries.csv`** [Stage 2 stress testing]: the 12 adversarial questions used with the 12 stress emails.
- **`enron_mapping.csv`**: maps each `EN001` to `EN050` ID back to the original Enron filename, sender, subject and date so anything in the cleaned corpus can be traced to its source.

### The annotations (which emails count as "relevant" for each question, in `evaluation/core_data/`)

The primary annotator selected ground-truth emails directly when authoring the query sets. To validate those labels, a second annotator was presented with 40 random queries (20 per corpus), each shown with 5 candidate emails (the primary's ground-truth plus distractors drawn from the non-relevant pool), and asked to mark each as relevant (1) or not (0) without prior knowledge of the primary's labels. This produces 200 query-email pairs (40 queries times 5 candidates) for the alignment computation.

- **`primary_gt_annotations.csv`**: the primary annotator's ground-truth selections, expanded out into the same 200-row format as the inter-rater file so the two can be compared row-by-row.
- **`inter_rater_gt_annotations.csv`**: the second annotator's labels for those 200 pairs. Agreement between these two files is the ground-truth validation.

### The rater scores (Stage 2, in `evaluation/core_data/`)

This is where the human rating of `live_answers.csv` lives. For the 100 live answers produced by the running system in step 5, two people scored each answer on:

- **AQ (Answer Quality)** on a 0-2 scale: 0 means wrong, 1 means partially correct, 2 means fully correct.
- **CF (Citation Fidelity)** as a yes/no: did the system actually cite a source for every claim it made?

These scores live in:

- **`primary_rater_scores.csv`** [Stage 2]: the primary rater's scores for all 100 answers.
- **`inter_rater_scores.csv`** [Stage 2]: the second rater's scores for the same 100 answers. Agreement between these two files produces the inter-rater reliability numbers.

Both files reference the same 100 rows in `live_answers.csv` by `query_id`.

### The retrieval results (Stage 1, in `evaluation/runs/`)

These are the raw outputs of step 3: for each query, which 4 emails the retriever picked, recorded once per system per corpus. The LLM is not involved at this stage. These files are what `compute_metrics.py` reads to produce the headline retrieval tables.

- **`runs/bm25/synthetic_results.csv`** and **`runs/bm25/enron_results.csv`** [Stage 1]: results from the keyword-based retriever (BM25 only).
- **`runs/dense/synthetic_results.csv`** and **`runs/dense/enron_results.csv`** [Stage 1]: results from the embedding-based retriever (dense only).
- **`runs/hybrid/synthetic_results.csv`** and **`runs/hybrid/enron_results.csv`** [Stage 1]: results from the combined retriever (BM25 plus dense plus RRF plus rerank). This is the system actually deployed in the add-in.
- **`synthetic_stress_results.csv`** (in `core_data/`): retrieval output for the 12 adversarial stress queries.

Six main result files, because there are three retrieval systems times two corpora.

### The live system run (Stage 2, in `evaluation/runs/live/`)

This is what happens when the deployed Outlook add-in is actually used: a query goes in, hybrid retrieval runs, the LLM generates an answer, and the answer comes back with citations. Produced by step 5.

- **`live_answers.csv`** [Stage 2]: every question the live system was asked, the answer it produced, which emails it cited, whether it refused to answer, and how long every stage took (embedding, vector search, rerank, LLM inference). **This is the file the two human raters score in step 7. The AQ and CF columns in `primary_rater_scores.csv` and `inter_rater_scores.csv` correspond row-by-row to the answers in this file.**
- **`live_latency_summary.csv`** [Stage 2]: a one-row summary of all 100 live queries (averages, p95s, CPU and memory peaks).
- **`live_log.jsonl`** [Stage 2]: the same data as `live_answers.csv` but in line-by-line JSON.

### The summary metrics (in `evaluation/derived_metrics/`)

Headline files, the final outputs of the evaluation pipeline.

- **`metrics_summary.csv`** [Stage 1]: the main retrieval results table. For each retrieval system and each corpus, gives Recall@1, Recall@4, Hit@1, Hit@4, MRR (Mean Reciprocal Rank) and Precision@4. These are standard information-retrieval metrics measuring how often the right email was in the top 1 or top 4 results.
- **`metrics_by_cardinality.csv`** [Stage 1]: the same metrics split by question difficulty (questions needing 1 email vs 2 vs 3 or more). Shows how the system performs on easy vs hard questions.
- **`per_query_metrics.csv`** [Stage 1]: the same metrics one row per query, so individual failures can be inspected.
- **`latency_summary.csv`** [Stage 1]: offline retrieval latency per system and corpus.
- **`ingestion_summary.csv`** [Stage 2]: how long it takes to index 50 emails, averaged over 5 full runs.
- **`human_eval_summary.csv`** [Stage 2]: average AQ score, average CF score, refusal rate, and Gwet's AC2 agreement between the two raters with 95% confidence intervals.
- **`gt_alignment_summary.csv`**: Gwet's AC2 between the two annotators on the relevance labels themselves. Provides the ground-truth validation.
- **`gt_alignemnt_disagreements.csv`**: the specific question-email pairs where the two annotators disagreed, listed individually for transparency.

### The figures (in `evaluation/figures/`)

Three PNGs generated from the summary CSVs above:

- **`fig01_hit4.png`** [Stage 1]: bar chart of Hit@4 (was the right email in the top 4?) for each system and corpus.
- **`fig02_mrr.png`** [Stage 1]: bar chart of MRR for each system and corpus.
- **`fig03_latency_breakdown.png`** [Stage 2]: stacked bar chart showing where the time goes during a live query, embedding vs vector search vs rerank vs LLM inference.

### The error analysis

- **`error_analysis_join.csv`** (in `core_data/`) [Stage 2]: a manually-curated spreadsheet that pulls together, for every query the live system answered poorly (AQ < 2 or CF = 0), the question, the AQ and CF scores, the retrieved emails, the ground-truth emails, and the system's answer. Used in the qualitative error analysis to figure out why specific failures happened. Built by joining `live_answers.csv`, `primary_rater_scores.csv` and the ground-truth columns from `synthetic_queries_w_gt.csv` by hand.

### The runtime logs

- **`latency_log.jsonl`** (at the project root): every ingestion and query event the backend has ever processed, written in real time as the system runs. Used by `compute_ingestion_stats.py` to measure ingestion timing in step 6.
- **`runs/retrieval_log.jsonl`** [Stage 1]: a similar log written by the offline retrieval script in step 3, recording every retrieval run.
- **`evaluation/logs/`**: the same query and ingestion events in a separate location, written by the backend specifically for evaluation when `EVAL_LOG_DIR` resolves to its default. Cleared between experiment runs via `POST /eval_logs/clear`.


## Code file mapping

A quick reference for what each source file is responsible for. Nothing in this section is generated data, only code.

### Backend Python modules (`backend/`)

| File | Role |
|---|---|
| `backend/main.py` | FastAPI app, defines `/health`, `/folders`, `/messages`, `/ingest`, `/query`, `/clear`, `/index/*`, `/eval_logs/clear`. Logs every query and ingestion event to JSONL for evaluation. |
| `backend/email_processor.py` | Core RAG pipeline: chunking, embedding, ChromaDB upsert, BM25 plus dense plus RRF retrieval, cross-encoder rerank. |
| `backend/embedding_service.py` | Sentence-transformer embedding wrapper (BGE-small-en-v1.5). |
| `backend/chroma_service.py` | ChromaDB persistent client and collection helpers. |
| `backend/chroma_embedder.py` | Custom embedding function adapter for ChromaDB's interface. |
| `backend/cross_encoder_reranker.py` | Cross-encoder rerank stage (ms-marco-MiniLM-L-6-v2). |
| `backend/database.py` | SQLite schema, ingestion tracking, metadata storage. |
| `backend/graph_client.py` | Microsoft Graph API client for folders and messages. |
| `backend/ollama_client.py` | Streaming HTTP client for the local Ollama LLM, captures CPU and memory during inference. |
| `backend/timing_utils.py` | Lightweight timing decorators used across the pipeline. |
| `backend/models/schemas.py` | Pydantic response models for the API. |

### Tests (`tests/`)

| File | Role |
|---|---|
| `tests/test_database.py` | SQLite schema and ingestion-tracking tests. |
| `tests/test_email_processor.py` | Chunking, retrieval and rerank pipeline tests. |
| `tests/test_main_helpers.py` | Tests for the EID extraction, refusal detection and JSONL logging helpers. |

### Frontend (`frontend/`)

| File | Role |
|---|---|
| `frontend/manifest.xml` | Outlook add-in manifest, defines task pane URL, permissions, icons. |
| `frontend/src/api/backend.ts` | Typed wrappers around the FastAPI endpoints. |
| `frontend/src/auth/msal.ts` | MSAL singleton, OAuth plus PKCE setup. |
| `frontend/src/auth/token.ts` | Token acquisition (silent plus interactive fallback). |
| `frontend/src/taskpane/taskpaneview.tsx` | Top-level task pane shell, routes between sign-in, chat and index manager. |
| `frontend/src/taskpane/office-init.ts` | Office.js bootstrap. |
| `frontend/src/taskpane/styles.css` | All add-in styling. |
| `frontend/src/taskpane/chat/storage.ts` | Chat history localStorage helpers. |
| `frontend/src/taskpane/components/welcomesignin.tsx` | Sign-in screen. |
| `frontend/src/taskpane/components/chatpane.tsx` | Chat UI, calls `/query`, renders answers with `[n]` citations. |
| `frontend/src/taskpane/components/indexmanager.tsx` | Wizard for selecting and ingesting emails. |
| `frontend/src/taskpane/components/emailpicker.tsx` | Specific-emails picker view. |
| `frontend/src/taskpane/components/ingestpreview.tsx` | Pre-ingest consent screen. |
| `frontend/src/taskpane/components/ingestprogress.tsx` | Progress bar during ingestion. |
| `frontend/src/taskpane/components/ingestresult.tsx` | Post-ingest summary. |
| `frontend/src/taskpane/components/clearmodal.tsx` | Confirmation modal for clearing the index. |
| `frontend/src/taskpane/ingest/runner.ts` | Orchestrates the ingest flow (Graph fetch, then backend `/ingest` batches). |
| `frontend/src/taskpane/ingest/types.ts` | Shared TypeScript types for the ingestion pipeline. |
| `frontend/src/taskpane/ui/primitives.tsx` | Shared button and input components. |

### Evaluation scripts (`evaluation/scripts/`)

| Script | Stage | Reads | Writes |
|---|---|---|---|
| `parse_enron_emails.py` | Setup | Raw Enron files in `Email_source_files/enron_emails/original_enron_emails/` | `EN001.txt` to `EN050.txt` in `parsed_emails/`, `core_data/enron_mapping.csv` |
| `build_index.py` | Stage 1 | `Core_50_emails/E*.txt` and/or `parsed_emails/EN*.txt` | `evaluation/indexes/{corpus}/` |
| `run_retrieval.py` | Stage 1 | Indexes plus query CSVs in `core_data/` | `evaluation/runs/{system}/{corpus}_results.csv`, `runs/retrieval_log.jsonl` |
| `compute_metrics.py` | Stage 1 | All retrieval result CSVs | `metrics_summary.csv`, `metrics_by_cardinality.csv`, `per_query_metrics.csv`, `latency_summary.csv` |
| `run_live_production.py` | Stage 2 | `core_data/synthetic_queries_w_gt.csv`, live backend | `runs/live/live_answers.csv`, `runs/live/live_latency_summary.csv`, `runs/live/live_log.jsonl` |
| `compute_ingestion_stats.py` | Stage 2 | `latency_log.jsonl` (project root) | `derived_metrics/ingestion_summary.csv` |
| `compute_human_eval.py` | Stage 2 | `core_data/primary_rater_scores.csv`, `core_data/inter_rater_scores.csv` | `derived_metrics/human_eval_summary.csv` |
| `compute_gt_alignment.py` | Validation | `core_data/primary_gt_annotations.csv`, `core_data/inter_rater_gt_annotations.csv` | `derived_metrics/gt_alignment_summary.csv`, `derived_metrics/gt_alignemnt_disagreements.csv` |
| `generate_figures.py` | Both stages | `derived_metrics/metrics_summary.csv` (Stage 1), `runs/live/live_latency_summary.csv` (Stage 2) | `figures/fig01_hit4.png`, `figures/fig02_mrr.png`, `figures/fig03_latency_breakdown.png` |


## Notes on reproducibility

- Every retrieval parameter that affects results (`RETRIEVAL_INTERNAL_K=20`, `RETRIEVAL_RETURN_K=4`, `RERANK_TOP_CHUNKS=20`, RRF k=60, chunk size 320 words, 10% overlap) is hardcoded as a constant in `backend/email_processor.py` and mirrored exactly in `evaluation/scripts/build_index.py` and `evaluation/scripts/run_retrieval.py`. Changing one without changing the others will desync the offline evaluation from the deployed backend.
- Stage 1 retrieval results are deterministic. Re-running steps 1 to 4 with the same models and parameters produces identical CSVs because all stochastic components (embedding, BM25, RRF, rerank) are deterministic.
- Stage 2 LLM answers are not deterministic by default. Generation runs at temperature 0.4 with nucleus sampling (top-p 0.9), and Ollama does not pin a seed unless one is configured. The AQ and CF rater scores in `primary_rater_scores.csv` and `inter_rater_scores.csv` correspond to the specific answers in `live_answers.csv` shipped here; re-running step 5 will produce different generated text and so the existing rater scores will no longer apply row-by-row.
- All processing is local. The only outbound network calls during normal operation are to `login.microsoftonline.com` (sign-in) and `graph.microsoft.com` (mail fetch). No email content is sent to any third-party LLM provider.


## Third-party libraries and acknowledgements

This project uses a number of open-source libraries and pretrained models. None of these were authored by me. All other code (the FastAPI app, the React/TypeScript add-in, the RAG pipeline, the evaluation scripts, the synthetic email corpus, and the human-evaluation framework) is my own work.

### Models

- **BAAI/bge-small-en-v1.5**: sentence-embedding model used to encode email chunks and queries (384-dim vectors). Apache 2.0.
- **cross-encoder/ms-marco-MiniLM-L-6-v2**: cross-encoder used for the rerank stage. Apache 2.0.
- **qwen2.5:3b**: small instruction-tuned LLM run locally via Ollama for answer generation. Tongyi Qianwen License.

### Backend Python libraries

- **FastAPI**, **Uvicorn**, **Starlette**, **Pydantic**: web framework and async server.
- **ChromaDB**: local persistent vector store.
- **sentence-transformers**, **transformers**, **tokenizers**, **huggingface-hub**, **safetensors**: embedding and cross-encoder model loading and inference.
- **PyTorch (CPU)**, **torchvision (CPU)**, **torchaudio (CPU)**: tensor backend used by the transformer models.
- **fastembed**, **onnxruntime**: fallback embedding paths.
- **rank-bm25**: BM25 lexical retrieval used in the hybrid system.
- **MSAL for Python**, **PyJWT**, **cryptography**: authentication helpers (the deployed token flow runs in the frontend; these support backend test paths).
- **requests**, **httpx**: HTTP clients for Microsoft Graph and Ollama.
- **python-dotenv**: environment variable loading.
- **psutil**: backend, Ollama and add-in CPU and memory measurement during the live evaluation.
- **pandas**, **numpy**, **scipy**, **scikit-learn**, **matplotlib**, **seaborn**: evaluation, statistics and figure generation.
- **pytest**: backend unit tests.

The full pinned set, including transitive dependencies, is in `requirements.txt`.

### Frontend libraries

- **React 18** and **ReactDOM**: UI framework.
- **TypeScript**, **Vite**: build tooling.
- **@azure/msal-browser**: OAuth 2.0 plus PKCE authentication against Azure AD.
- **Office.js** (loaded from Microsoft's CDN per Outlook add-in conventions): the host Office runtime APIs.

### External services and data

- **Microsoft Graph API**: used to read the user's mail folders and messages with their delegated token. Mail.Read and User.Read scopes only.
- **Microsoft identity platform / Azure AD**: sign-in and consent.
- **Ollama**: local LLM runtime (no remote inference).
- **Enron Email Dataset (Dasovich subset)**: public corpus used as a real-world evaluation set. Original files are preserved under `evaluation/Email_source_files/enron_emails/original_enron_emails/` and mapped to stable IDs by `parse_enron_emails.py`.

No email content from the live system is sent to any third-party LLM provider or external service.


## Author

Ruairi Bradley, 2026.