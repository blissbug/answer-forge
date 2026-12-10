# AnswerForge

AnswerForge is a prototype questionnaire workflow built around reusable
company knowledge and evidence-aware AI assistance. It supports document
ingestion, hybrid retrieval, answer generation, and human review.

## Roadmap

1. **Stage 1 — Knowledge Base:** workspaces, document ingestion,
   parser output/chunk inspection, pgvector retrieval, and lifecycle-safe
   removal.
2. **Stage 2 — Questionnaire Workflow:** CSV/XLSX mapping/import,
   answer versions, manual evidence, review decisions, and CSV export.
3. **Stage 3 — Agent Orchestration:** bounded retrieval,
   grounded drafts, verification, AgentRun tracing, and Redis/RQ workers.
4. **Stage 4 — Retrieval and ingestion:** hybrid retrieval, HNSW and full-text
   indexes, and an asynchronous ingestion worker.

## Architecture

```text
                  Next.js
                     |
                     v
                  FastAPI
                /    |    \
               v     v     v
        PostgreSQL  Storage  Redis/RQ Worker
         + pgvector             |
                |               v
                v          LLM Provider
          Embedding Provider
```

```text
Upload → Parse → Chunk → Embed → Store → Search
```

The frontend is in `frontend/`; the FastAPI application, Alembic migration, and
tests are in `backend/`. The local PostgreSQL 16 image includes pgvector.

The previous hybrid retrieval implementation is the working baseline. See [the
retrieval comparison](docs/retrieval-benchmark.md) for experimental results and limitations.

## Retrieval experiments and decisions

The app uses bounded multi-step research: it retrieves company passages, assesses
whether they answer the question, and can search again using a model-suggested
query. The collected evidence feeds a draft, an independent verification step,
and human review. The Gemini function-calling prototype was evaluated and removed;
it is not part of the current answer path.

We investigated identifier misses such as `506`: PostgreSQL's strict full-text
query required all terms, while a verbose follow-up ranked the target poorly in
vector search. The retained hybrid combines dense, full-text, exact-identifier
and lower-weight relaxed keyword candidates using reciprocal-rank fusion (RRF).
We also tested BM25 with RRF, exact-ID matching and alternative weights. On a
15-question fictional development set, the previous hybrid achieved recall@5
0.967, MRR@5 0.933 and nDCG@5 0.925; the initial BM25 hybrid scored 0.833,
0.833 and 0.816. A weighted BM25/ID variant recovered recall to 0.967 but
its MRR and nDCG remained lower (0.883 and 0.887). We retained the prior hybrid.

We compared the previous research loop against an experimental Gemini tool
loop. In one paired 12-case development run, both answered 7/8 answerable
questions and abstained on 4/4 missing/conflicting cases. In one separate
12-case challenge run, both answered 8/8 and abstained on 4/4; mean elapsed
times were 10.18 s for the previous loop and 11.73 s for tool calling. A
long-document multi-hop run produced different outcomes when the two approaches
retrieved different evidence; when given the same five chunks, both answered
the original case and both abstained on an explicit contradiction in 3/3 runs.

These are small, synthetic, developer-labeled experiments, not production
accuracy claims. The challenge cases share an author with development, have
now been used, and are not an independent held-out set. The timings include
provider and network variability; answer and citation judgments are not
independently reviewed. The edited development fixture has changed since some
earlier runs. See [retrieval findings](docs/retrieval-benchmark.md) and
[research comparisons](docs/research-comparison.md) for data and limitations.

## Run locally

Use the Docker Compose stack and its same-origin Caddy proxy. Configure Google sign-in and the provider keys following [docs/demo.md](docs/demo.md), then run:

```sh
docker compose build
docker compose up -d db redis
docker compose run --rm --no-deps api alembic upgrade head
docker compose up -d
```

Open http://localhost. The landing page is public; workspaces require Google sign-in. Existing demo workspaces require an explicit owner assignment described in the setup guide. The configured embedding dimensions must match the migrated vector column (1536 by default).

## Run with Docker

For a production-like local stack with Caddy, FastAPI, the RQ worker,
PostgreSQL/pgvector, Redis, and Next.js, see [docs/deployment.md](docs/deployment.md).
The stack is reached at <http://localhost>; the proxied health endpoint is
<http://localhost/api/health>.

## API

- `GET /health`
- `POST|GET /workspaces`, `GET /workspaces/{id}`
- `POST|GET /workspaces/{id}/documents` (list uses `active`, `removed`, or
  `all` visibility)
- `GET /documents/{id}`, `/content`, `/chunks`, and `/original`
- `PATCH /documents/{id}` for notes
- `POST /documents/{id}/remove`
- `POST /workspaces/{id}/search`
- `POST /workspaces/{id}/knowledge/ask` (ephemeral grounded answer; optional active `document_id` scope)
- `POST /workspaces/{id}/questionnaires/preview`, then `POST /workspaces/{id}/questionnaires`
- `GET /workspaces/{id}/questionnaires`, `GET /questionnaires/{id}`, and `/questions`
- `DELETE /questionnaires/{id}` permanently removes a questionnaire, its questions,
  answer history, and retained questionnaire source file.
- `POST /questions/{id}/answers`, `/approve`, `/reject`, and `/not-applicable`
- `GET /questions/{id}/answers`, `GET /answer-versions/{id}`, and `/citations`
- `POST /answer-versions/{id}/citations`, `DELETE /citations/{id}`
- `GET /questionnaires/{id}/export?format=csv`

The questionnaire export contains the configured question and answer columns,
and includes only questions currently marked **APPROVED** with an answer.
- `POST /questionnaires/{id}/generate`, `POST /questions/{id}/generate`, and `/regenerate`
- `GET /agent-runs/{id}` and `GET /questions/{id}/agent-runs`

## Stage 3 design

Generation is an automation layer over the same AnswerVersion and
Citation model used by human review. An AgentRun performs a bounded research,
draft, and verification sequence outside database transactions; one short
transaction then persists an AGENT version, citation snapshots, current pointer,
question state, and run outcome together. Missing evidence is a successful,
deterministic abstention that still goes to human review. Redis/RQ only enqueue
and invoke work—the core orchestrator remains directly testable without them.

## Stage 2 design

The application creates `AnswerVersion` rows for answer edits; the `Question` owns its review
state. Evidence coverage is a separate field, and every `Citation` snapshots
quoted text and provenance. Citations can currently be added or removed, and
questionnaire deletion removes history, so these records are not immutable
audit logs. The snapshots preserve evidence when a
knowledge document is removed and its chunks are deleted. Export is an action,
not a questionnaire lifecycle state.

## Removal behaviour

**Remove from Knowledge** intentionally preserves the `Document` record and
the original stored source file. It sets `is_deleted = true` and `deleted_at`,
then hard-deletes the document's chunks and embeddings. The source immediately
stops appearing in retrieval; repeat removal requests are safe.

This split is intentional: a later `Citation` can retain a snapshot of its
quoted text/page/section and continue naming a removed source even after its
chunk is gone. One day after creation, the automatic cleanup permanently deletes
the document, its original file, and its citations. Questionnaires and their
questions, answers, and original files are also permanently deleted one day
after creation. Cleanup runs every minute while the API is running.

Uploads default to 20 MB per file and 100 documents across the installation;
configure these with `MAX_UPLOAD_SIZE_MB` and `MAX_DOCUMENTS`. Requests default
to 120 per client address per minute (`RATE_LIMIT_PER_MINUTE`); Redis must be
available. Deployments behind a proxy must configure trusted proxy addresses so
the API receives the real client address.

## Important design decisions

- **Soft document lifecycle, hard chunk deletion:** preserves historical source
  identity while eliminating active retrievable evidence.
- **Snapshot evidence later:** citations should store quoted text because chunk
  IDs may become null after removal; keeping all chunks forever is simpler but
  conflicts with removing active knowledge.
- **Local `FileStorage`:** fastest local setup and a clean `save/exists/get_path`
  contract. It will be replaced by an S3-compatible implementation for shared,
  durable deployments.
- **PostgreSQL + pgvector:** relational lifecycle data and vector queries share
  a transaction boundary. At much larger scale, indexing/tuning or a separate
  retrieval service may be warranted.
- **Paragraph-aware character chunks:** a defensible, inspectable baseline with
  overlap and page/offset metadata. Semantic chunking is deferred until
  evaluation proves it useful.
- **Embedding abstraction:** ingestion and search depend on a small interface;
  the current Gemini Embedding 2 implementation uses 1536-dimensional output
  and retrieval-specific query/document formatting. Changing providers or
  dimensions requires re-embedding/migration work.
- **Workspace-scoped retrieval:** the SQL join filters both workspace and
  `is_deleted = false` before top-k ranking, avoiding cross-company evidence.
- **Asynchronous ingestion:** uploads create an ingestion run processed by the
  `answerforge-ingestion` worker; the API and worker need shared storage.

## Limits today

- Local filesystem storage
- No representative, held-out retrieval or answer-quality benchmark
- PDF/TXT/MD only; PDF OCR is not enabled
- Google sign-in and workspace access are available; multi-user collaboration
  and a complete independent security audit remain unfinished
- No public-web browsing, autonomous approval, source-authority policy, or
  unbounded agent loops

## Tests

Run `cd backend && pytest`. Tests cover parsing failure modes, chunk ordering
and overlap, the critical removal lifecycle, questionnaire import, and the
independent retrieval/end-to-end evaluation metrics. Add a PostgreSQL test
database for API-level upload/retrieval and queued-worker integration tests
when running this as CI.

For a reproducible walkthrough and fictional sample data, see
[docs/demo.md](docs/demo.md). The [evaluation guide](docs/evaluation.md)
explains how to collect labels and report AI quality without inventing results.

## Guided sample and demo video

The home screen links to downloadable fictional sample files and walks visitors through the workflow. Set `NEXT_PUBLIC_DEMO_VIDEO_URL` to an HTTPS video URL or a file in `frontend/public` (for example `/demo.mp4`) before building the frontend. If unset, the screen displays a placeholder. Next.js public environment variables are embedded at build time; rebuild after changing it. See [docs/roadmap.md](docs/roadmap.md) for the planned security, AI evaluation, and UI work.

## Workspace access

The landing page is public. Workspace access uses Google sign-in and the
workspace authorization described in [docs/demo.md](docs/demo.md). Public use
requires HTTPS and the deployment checks in that guide.
