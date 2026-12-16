# Docker Compose deployment

## GitHub Actions: tests now, optional automatic deployment later

The repository workflow `.github/workflows/ci.yml` runs backend pytest and a
frontend production build on pushes and pull requests. The deployment job runs
only after both pass on a `main` push **and** the repository variable
`AUTO_DEPLOY_ENABLED` is exactly `true`. Leave that variable unset while
deployment is deferred. Nothing is configured on GitHub or the VPS merely by
editing this file locally; the workflow starts running after it is committed and
pushed. Pull requests never deploy.

When ready to enable deployment:

1. Independently verify the VPS SSH host key using its provider console. The
   host key changed from the previously verified key, so do not trust a fresh
   `ssh-keyscan` result without comparing its fingerprint to the console.
2. Prepare a dedicated SSH deployment key and a server account with access to
   the existing checkout and Docker Compose. Docker access is effectively root
   access: protect the key accordingly. The VPS checkout needs access to the
   GitHub repository using its own read-only credentials if it is private.
   Ensure the checkout is on `main`, is clean, has the correct `origin`, and
   retains the production `.env` locally. Do not commit that file. Back up the
   database and upload volume, and verify recovery before enabling deployment.
3. In GitHub **Settings → Secrets and variables → Actions**, add repository
   variables `DEPLOY_SSH_HOST` (hostname or IPv4), `DEPLOY_SSH_USER`,
   `DEPLOY_PATH` (absolute checkout path without spaces), and
   `DEPLOY_HEALTH_URL` (the public HTTPS `/api/health` URL). Add secrets
   `DEPLOY_SSH_PRIVATE_KEY` (the entire private key) and
   `DEPLOY_SSH_KNOWN_HOSTS` (the host-key line whose fingerprint was verified).
   Keep all private keys and application credentials out of the repository.
4. Review the `production` environment settings and enable automatic deployment
   by setting repository variable `AUTO_DEPLOY_ENABLED` to `true` only when
   ready. The next push to `main` deploys if both CI jobs pass. Setting it to
   anything else, or removing it, disables new deployments; it does not stop a
   deployment already running. Check the GitHub Actions run and public health
   endpoint after the first deployment.

The server job refuses a dirty checkout, a non-`main` branch, or a commit that
is no longer the fetched `main` tip; it only fast-forwards, builds sequentially
to reduce peak resource use, applies Alembic migrations, restarts Compose and
checks HTTPS health. It does not delete named volumes. The health endpoint does
not verify Google sign-in, background jobs or answer quality; smoke-test these
separately. Builds and migrations can still cause downtime, exceed a 2 GB VPS's
resources, or fail after the checkout/migration has changed. There is no
automatic database rollback: inspect logs and restore a tested backup when
needed, then return the checkout and application images to a compatible
revision. Review migrations for backward compatibility before merging.

AnswerForge runs as seven Compose services on one bridge network. Caddy is the
only public ingress; PostgreSQL, Redis, FastAPI, and Next.js are internal.

```text
browser -> caddy:80 -> /api/* -> api:8000 -> db:5432 / redis:6379
                    -> /*    -> frontend:3000
```

The `api`, `worker`, and `ingestion-worker` services build the same `backend/Dockerfile` image and
share the `upload_data` volume mounted at `/app/storage`. This is required so a
file uploaded by the API is readable by any processing job. PostgreSQL uses
`pgvector/pgvector:pg16`; Redis uses AOF persistence. Named volumes preserve
state across restarts and normal `down`/`up` cycles.

The agent worker consumes `answerforge-agent`; the ingestion worker consumes
`answerforge-ingestion`. Both are required for the complete demonstration.
The base Compose file does not publish PostgreSQL or Redis ports to the host.
For a host-run API, add `-f docker-compose.local.yml` as described in the README;
that override publishes the ports to loopback only.

## First run

```bash
cp .env.example .env
# Configure Google OAuth and PUBLIC_BASE_URL as described in docs/demo.md first.
# Add GEMINI_API_KEY (or EMBEDDING_API_KEY) to .env for embeddings/generation.
docker compose config --quiet
docker compose build
docker compose up -d db redis
docker compose ps
docker compose run --rm api alembic upgrade head
docker compose up -d
docker compose ps
```

After entering the generated demo credentials, the application is available at <http://localhost>. The protected proxied health check is
<http://localhost/api/health>.

Migrations are deliberately explicit and are not run automatically by API or
worker containers:

```bash
docker compose run --rm api alembic upgrade head
```

## Environment variables

The root `.env.example` documents the complete stack. The important container
values are:

| Variable | Container value | Purpose |
|---|---|---|
| `DATABASE_URL` | `postgresql+psycopg://...@db:5432/...` | SQLAlchemy/pgvector connection |
| `REDIS_URL` | `redis://redis:6379/0` | RQ queue connection |
| `STORAGE_PATH` | `/app/storage` | Shared API/worker upload volume |
| `NEXT_PUBLIC_API_URL` | `/api` | Browser calls through Caddy |
| `INTERNAL_API_BASE_URL` | `http://api:8000` | Reserved for server-side Next routes |
| `CORS_ORIGINS` | localhost origins | Direct-development browser support |

Never put provider credentials in a Dockerfile or Compose file. `.env` is
ignored by the backend image and should remain local.

## Public MCP and Auth0

Keep the landing page public and configure the following values in the VPS's
existing private `.env`; do not replace the file or copy local development
secrets over it:

- `PUBLIC_BASE_URL=https://answer-forge.duckdns.org`
- `AUTH0_DOMAIN` is the Auth0 tenant domain, without `https://` or a trailing slash.
- `AUTH0_AUDIENCE=https://answer-forge.duckdns.org/mcp` must exactly match the
  public Auth0 API identifier and MCP resource URL.
- `AUTH0_LINK_CLIENT_ID` and `AUTH0_LINK_CLIENT_SECRET` are from the Auth0
  account-linking application. Keep the secret only on the server.
- Preserve the existing Google credentials, database credentials, Gemini key,
  `CADDY_SITE`, `CADDY_BIND_HOST` and other production settings.

In the Auth0 account-linking application, allow
`https://answer-forge.duckdns.org/api/auth/auth0/callback`. The public Auth0 API
needs user-delegated `documents:read` and, for uploads, `documents:write`.
Configure user consent and third-party grants for the intended clients; do not
grant anonymous or machine-to-machine access for this user-driven flow.
Dynamic client registration is subject to the tenant's application limit. On
Google's existing web OAuth client, keep the authorized redirect URI
`https://answer-forge.duckdns.org/api/auth/google/callback`.

Public MCP was tested only locally. Before advertising it, verify public OAuth
discovery and HTTPS, a fresh linked user, read-only and write-scoped clients,
cross-workspace denial, upload/ingestion, and a document-backed answer. The
current server advertises only `documents:read` at connection time; some
clients require explicit reauthorization requesting both scopes for uploads.

## Logs and operations

```bash
docker compose logs --tail=100 api
docker compose logs --tail=100 worker
docker compose logs --tail=100 frontend
docker compose logs --tail=100 caddy
docker compose restart
docker compose down
docker compose up -d
```

Do not use `docker compose down -v` unless intentionally deleting all named
database, Redis, upload, or Caddy data.

## Validation

```bash
curl http://localhost/api/health
curl -I http://localhost
docker compose ps
backend/.venv/bin/python -m pytest -q
```

The production image does not include test dependencies. Run the repository
virtual-environment suite (`backend/.venv/bin/python -m pytest -q`) or build a
temporary development image if container-only test execution is required.

An end-to-end upload can only reach `READY` when a valid Gemini embedding key
with available quota is configured. Without it, API health and database
migrations remain testable but embedding/generation must be treated as
unverified; never fake a provider response.

## Small VPS outline

Install Docker Engine and Compose on a single VM, copy the repository and a
permissioned `.env`, then run the first-run commands above. Point DNS at the
VM, replace `http://localhost` in `caddy/Caddyfile` with the real domain, and
remove any external port other than Caddy's 80/443 bindings when enabling TLS.
Use encrypted off-host PostgreSQL backups (including the pgvector database),
retain the `upload_data` volume or back it up separately, and protect the
provider key and `.env` with VM secret/file permissions.

## Troubleshooting

- `api` unhealthy: inspect API logs and verify the `db` healthcheck, URL, and
  migration status.
- `worker` idle: confirm Redis is healthy and that its queue is exactly
  `answerforge-agent`.
- Ingestion stays queued: check `ingestion-worker` and its `answerforge-ingestion` queue.
- `/api/health` returns 401: provide the demo credentials; if it otherwise fails, check Caddy logs and remember that
  `handle_path` removes `/api` because FastAPI routes start at `/health`, not
  `/api/health`.
- Upload processing fails: inspect document metadata and confirm both API and
  worker use `/app/storage` on `upload_data`; then verify Gemini credentials.
- Port 80 is busy: stop the conflicting local service or temporarily change
  only the host-side Caddy mapping for local testing.

## Workspace protection

Google sign-in protects workspaces and the landing page stays public. Configure Google OAuth and the HTTPS public base URL as described in [demo.md](demo.md). Keep PostgreSQL, Redis, FastAPI, and Next.js private behind Caddy.
