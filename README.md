# AnswerForge

AnswerForge turns company documents into cited answers for security questionnaires.
Upload documents, review each draft and its evidence, then export approved answers to CSV.

**Live app:** [answer-forge.duckdns.org](https://answer-forge.duckdns.org/)

## The hard problem: knowing when an answer is supported

A plausible answer can still cite the wrong document, miss one part of a question, or use an outdated policy. We built an eval corpus with questions, expected answers, and cases where the right response is to abstain or flag a conflict. Running the real answer pipeline against it let us inspect retrieved passages, citations, and failures instead of relying on a single score.

That led us to try different chunk sizes, dense and hybrid search, and rerankers. Keeping document structure in the chunks and reranking candidates improved retrieval in our development corpus. The evals also showed where a judge gave misleading scores, so we versioned that scoring change rather than presenting it as an answer-quality gain. See [evaluation details](docs/evaluation.md) and [the investigation](docs/evaluation-development-journey.md).

## What broke

We had a retrieval system that could find the right document but still miss a crucial passage. In one case, it omitted a $500 fee and confidently gave an incomplete total. I traced the candidates and found that numeric matching had pushed the fee outside the top five; I also found the verifier had accepted the incomplete answer. 
Rather than remove numeric matching globally, I compared chunking and ranking approaches, audited the evaluation judge’s reasoning, and introduced a versioned partial-support metric without overwriting the original. 
Structure-aware chunks plus Gemini reranking produced the best retrieval-only result, so I ported that approach with a fallback. 

---

## What it does

- **Knowledge workspace** - workspace-scoped PDF, TXT, and Markdown ingestion with asynchronous parsing (PDF text extraction, page metadata), structure-aware chunking (900 characters / 120 overlap, heading paths and table rows kept together), Gemini embeddings, and live processing updates.
- **Retrieval and reranking** - dense vector search proposes the top 12 candidate chunks, a Gemini structured-output reranker orders the best 5, and any reranker failure falls back to dense order. Hybrid dense + PostgreSQL full-text + identifier/relaxed-lexical fusion remains available when reranking is disabled or embeddings are unavailable.
- **Bounded multi-step research** - assesses whether retrieved passages answer the question, can run follow-up searches from a model-suggested query, then drafts an answer, independently verifies it, allows one revision, and validates citations against supplied chunks.
- **Safe grounding** - deterministic insufficient-evidence responses when evidence is missing, conflicting, or citations cannot be verified; citation snapshots preserve quoted text and source identity even after a document is removed from active knowledge.
- **Questionnaire workflow** - CSV/XLSX questionnaire import with column mapping, per-question generation and regeneration, answer versions, evidence status, citation inspection, approve/reject/not-applicable review states, and CSV export of approved answers.
- **Workspaces and auth** - Google OpenID Connect sign-in, session cookies, workspace membership checks on every resource and background job, upload limits, and per-client rate limiting.
- **MCP access** - optional authenticated MCP server with Auth0 account linking for read/search Q&A and document upload tools.
- **Evaluation suite** - versioned fictional corpus, real application runner, Ragas metrics, outcome judge, judge-agreement report, trace diagnostics, retry/preflight helpers, and progress tracking.

## How it works

```text
Upload -> Parse -> Chunk -> Embed -> Store
                                      |
Question -> Retrieval -> Rerank -> Evidence assessment -> Draft -> Verify -> Review -> Export
              |          |               |
              |          `-- fallback    `-- follow-up ---- `-- abstain if unsupported
              `-- dense top-12 / hybrid
```

The landing page includes downloadable fictional samples (`docs/samples/company-security.md` and `docs/samples/questionnaire.csv`, served from `frontend/public/samples/`) and an optional walkthrough video slot configured with `NEXT_PUBLIC_DEMO_VIDEO_URL`.

## Quick start

### Prerequisites

- Docker Desktop or Docker Engine with Compose v2
- A Google OAuth **Web application** client ([Google Cloud Console](https://console.cloud.google.com/))
- A Gemini API key

### 1. Configure the environment

```sh
cp .env.example .env
```

Edit `.env` and set:

```dotenv
GOOGLE_CLIENT_ID=your-google-client-id
GOOGLE_CLIENT_SECRET=your-google-client-secret
PUBLIC_BASE_URL=http://localhost
GEMINI_API_KEY=your-gemini-api-key
```

Add the exact authorized redirect URI `http://localhost/api/auth/google/callback` to the Google OAuth client. If your consent screen is in testing mode, add your Google account as a test user.

Defaults in `.env.example`: `LLM_MODEL=gemini-3.6-flash`, `EMBEDDING_MODEL=gemini-embedding-2`, `EMBEDDING_DIMENSIONS=1536`, `MAX_RETRIEVAL_ROUNDS=3`, `AGENT_RETRIEVAL_TOP_K=5`, `CHUNK_SIZE=900`, `CHUNK_OVERLAP=120`, `RETRIEVAL_RERANK_ENABLED=true`, `RETRIEVAL_RERANK_CANDIDATES=12`, `RETRIEVAL_RERANK_TIMEOUT_SECONDS=30`. The configured embedding dimensions must match the migrated vector column.

Changing chunking only affects newly ingested documents. **Re-ingest existing documents** (for example, remove and re-upload them) to replace legacy 1200/180 page chunks with structure-aware 900/120 chunks.

### 2. Build, migrate, and start

```sh
docker compose config --quiet
docker compose build
docker compose up -d db redis
docker compose run --rm --no-deps api alembic upgrade head
docker compose up -d
```

Open <http://localhost>. The landing page is public; the proxied health check is <http://localhost/api/health>. Migrations are explicit and are not run automatically by the API or worker containers.

### 3. Try the sample flow

1. Download the sample document and questionnaire from the **Try the sample** section of the landing page.
2. Choose **Get started**, sign in with Google, and create a workspace.
3. Upload `company-security.md` under **+ Add document** and wait for the status to become **Ready**. Open it to inspect extracted pages, chunks, metadata, and notes.
4. In **Company knowledge**, ask:
   - `How long are backups retained and how often are restore tests performed?` - produces a grounded answer with evidence status and citations.
   - `Does Cedarbridge hold a SOC 2 certification?` - returns an insufficient-evidence response instead of inventing a claim.
   - `Where is customer data hosted?` - abstains because the handbook explicitly does not establish hosting.
5. Import `questionnaire.csv` under **+ New Questionnaire**, map the question and answer columns, and import it.
6. Generate all drafts (or one question), open each answer, inspect citations and evidence status, edit if needed, and approve, reject, or mark not applicable.
7. Export the questionnaire CSV - only questions currently marked **APPROVED** with an answer are included.

See [docs/demo.md](docs/demo.md) for the full setup and demo guide, including existing-workspace owner assignment and demo-video configuration.

## Architecture

```text
                       Browser
                          |
                       Caddy :80/443
                    /          |          \
             /api/*             |           /*
                |               /mcp         |
              FastAPI -----------+-------> Next.js 15 / React 19
             /   |   \                          (App Router, Tailwind)
            v    v    v
  PostgreSQL   Redis   Shared upload volume
  + pgvector   / RQ        |
     |           |          v
     |      agent worker + ingestion worker
     |           |
     |           v
     |      Gemini (generation + reranking + embeddings)
     v
  Gemini embeddings
```

| Layer | Technology |
| --- | --- |
| Frontend | Next.js 15, React 19, TypeScript, Tailwind CSS |
| API | FastAPI, SQLAlchemy 2, Alembic, Pydantic Settings |
| Data | PostgreSQL 16 + pgvector, Redis with RQ queues |
| Ingestion | PDF/TXT/MD parsing, page metadata, structure-aware 900/120 character chunks, async ingestion worker |
| Retrieval | Dense top-12 -> Gemini structured-output rerank to top-5; fallback dense/hybrid RRF with lexical, exact ID, and relaxed keyword channels |
| AI | Gemini generation and reranking with structured outputs, Gemini embeddings |
| Edge | Caddy same-origin proxy for `/api/*`, `/mcp`, OAuth resource metadata, and the frontend |
| Integrations | Google OIDC sessions; optional Auth0-authenticated MCP server |

Compose services: `db`, `redis`, `api`, `worker`, `ingestion-worker`, `frontend`, and `caddy`. The agent and ingestion workers share the backend image and `upload_data` volume with the API. Compose details and deployment operations are in [docs/deployment.md](docs/deployment.md).

## Evaluation

The fictional corpus, runner, metric definitions, experiments, and limits are documented in [docs/evaluation.md](docs/evaluation.md). The [development journey](docs/evaluation-development-journey.md) explains the failures that led to changes in document authority, chunking, and retrieval.

### Full application evaluation: 23 December 2026

We evaluated the production-shaped knowledge-Q&A path on the existing fictional development set: **157 eligible cases** across 15 documents. The run used structure-aware **900/120** chunks, dense top-12 candidates, Gemini reranking to top-5, up to three retrieval rounds, `gemini-3.1-flash-lite` for generation, reranking and judging, and `gemini-embedding-001` for embeddings.

Mean application time was **5.87 seconds per case** on this run on local.

| Metric | Judge prompt | Mean | Scored cases |
| --- | --- | ---: | ---: |
| Context precision | Original Ragas | **85.40%** | 132 |
| Context precision | `partial-support-v1` | **97.14%** | 132 |
| Context recall | Original Ragas run | **95.13%** | 132 |
| Faithfulness | Original Ragas run | **89.69%** | 117 |

## API and MCP

Core HTTP routes (all workspace routes require a signed-in session and workspace membership):

- `GET /health`; authentication under `/api/auth/*` (`status`, `me`, `google/start`, `google/callback`, `logout`, optional Auth0 linking)
- `POST|GET /workspaces`, `GET /workspaces/{id}`
- `POST|GET /workspaces/{id}/documents`, `GET /documents/{id}`, `/content`, `/chunks`, `/original`, `PATCH /documents/{id}`, `POST /documents/{id}/remove`, retry ingestion, and `GET /workspaces/{id}/document-events` (SSE)
- `POST /workspaces/{id}/search`, `POST /workspaces/{id}/knowledge/ask` (optional active `document_id` scope)
- `POST /workspaces/{id}/questionnaires/preview`, `POST|GET /workspaces/{id}/questionnaires`, `GET /questionnaires/{id}`, `/questions`, `DELETE /questionnaires/{id}`
- `POST /questionnaires/{id}/generate`, `POST /questions/{id}/generate`, `/regenerate`
- `POST /questions/{id}/answers`, `/approve`, `/reject`, `/not-applicable`; `GET /questions/{id}/answers`, `GET /answer-versions/{id}`, `/citations`; add/delete citations
- `GET /questionnaires/{id}/export?format=csv`
- `GET /agent-runs/{id}`, `GET /questions/{id}/agent-runs`

MCP clients connect to `/mcp` through Auth0 access tokens linked to a signed-in Google user. Tools: `list_workspaces`, `list_documents`, `get_document_status`, `search_knowledge`, `ask_knowledge` (scope `documents:read`), and `upload_document` (scope `documents:write`). See [docs/mcp.md](docs/mcp.md).

## Local development and tests

Run backend tests from `backend/`:

```sh
cd backend
python -m venv .venv
.venv/Scripts/pip install -e ".[dev]"   # Windows; use .venv/bin/pip on macOS/Linux
.venv/Scripts/python -m pytest -q
```

For a host-run API against containerized dependencies:

```sh
docker compose -f docker-compose.yml -f docker-compose.local.yml up -d db redis
cd backend
# .env: DATABASE_URL=postgresql+psycopg://answerforge:answerforge-local@localhost:5432/answerforge
alembic upgrade head
uvicorn app.main:app --reload
```

For the frontend:

```sh
cd frontend
npm ci
npm run dev
```

Use `NEXT_PUBLIC_API_URL=http://localhost:8000` when running the frontend dev server separately from the API. The Docker Compose flow is the recommended way to exercise Caddy, OAuth callbacks, queues, and workers together. Frontend details are in [frontend/README.md](frontend/README.md).

Optional evaluation dependencies and commands are listed in [docs/evaluation.md](docs/evaluation.md); from `backend/`, install them with `pip install -e ".[eval]"`.

## Project layout

```text
.
|-- backend/              FastAPI app, services, workers, MCP server, Alembic, tests, evals
|   |-- app/              API routes, models, auth, grounding, retrieval, chunking, reranking, agents
|   |-- alembic/          Database migrations
|   |-- evals/            Corpus, runners, Ragas/outcome scoring and diagnostics
|   `-- tests/            Unit, API, lifecycle, auth, exporter, and evaluation tests
|-- frontend/             Next.js 15 application, components, styles, public samples
|-- caddy/                Caddy reverse proxy configuration
|-- docs/                 Setup, deployment, evaluation, grounding, identity, MCP docs
|-- scripts/              Local helper scripts
|-- .github/workflows/    CI, optional deployment, and manual Ragas workflow
`-- docker-compose.yml    7-service stack
```

## Documentation

- [Setup and guided demo](docs/demo.md)
- [Deployment and operations](docs/deployment.md)
- [Evaluation suite, commands, and metric definitions](docs/evaluation.md)
- [Grounding and citation checks](docs/grounding.md)
- [Identity, workspace access, and retention](docs/identity-architecture.md)
- [MCP server and Auth0](docs/mcp.md)
- [Frontend development](frontend/README.md)

## Configuration, retention, and current scope

- **Demo retention:** the API cleanup loop purges documents and questionnaires older than 24 hours (including stored files and associated citations). This is aimed at demo environments; configure a different retention policy for durable production storage.
- **Limits and rate limiting:** defaults are 20 MB per upload, 100 active documents, and 120 requests per client per minute. Configure with `MAX_UPLOAD_SIZE_MB`, `MAX_DOCUMENTS`, and `RATE_LIMIT_PER_MINUTE`; Redis must be available.
- **Supported formats:** PDF (text extraction, no OCR), TXT, and Markdown.
- **Storage:** local filesystem storage shared by API and workers. S3-compatible storage is a natural production upgrade.
- **Collaboration scope:** Google sign-in and per-workspace ownership are implemented; shared-workspace invitations and role-specific permissions are not yet implemented.
- **Model configuration:** changing embedding provider or dimensions requires re-embedding and a matching vector-column migration. `LLM_MODEL`, `EMBEDDING_MODEL`, `CHUNK_SIZE`, `CHUNK_OVERLAP`, and `RETRIEVAL_RERANK_*` configure generation, embeddings, chunking, and reranking.
- **Samples:** all sample documents and evaluation corpora are fictional; keep real provider keys and production `.env` files private.
