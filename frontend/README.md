# AnswerForge frontend

Next.js 15 (App Router), React 19, and Tailwind CSS frontend for AnswerForge.

## Pages and components

- `src/app/page.tsx` - signed-in application shell: workspaces, documents, questionnaires, review, and export.
- `src/app/demo-guide.tsx` - public landing page with the sample document/questionnaire downloads and demo video slot.
- `src/app/knowledge-workspace.tsx` - ask/search over workspace knowledge with evidence status and citations.
- `src/app/questionnaire-panel.tsx` - questionnaire generation, answer versions, citations, and human review.
- `src/app/sign-in.tsx` - Google sign-in screen.

## Local development

Install dependencies and start the dev server:

```bash
npm ci
npm run dev
```

Open http://localhost:3000. The frontend reads the API base URL from `NEXT_PUBLIC_API_URL` (default `/api`). When running the frontend separately from the API on port 8000, set:

```bash
NEXT_PUBLIC_API_URL=http://localhost:8000 npm run dev
```

For the full stack with Caddy routing `/api`, `/mcp`, and the frontend on one origin, use the root `docker compose` setup described in [../README.md](../README.md).

## Environment variables

| Variable | Purpose |
| --- | --- |
| `NEXT_PUBLIC_API_URL` | Browser-facing API base path or URL. Defaults to `/api` (same-origin via Caddy). |
| `NEXT_PUBLIC_DEMO_VIDEO_URL` | Optional URL for the walkthrough video on the landing page (for example `/demo.mp4` from `public/`). |

Both variables are inlined at build time; rebuild after changing them.

## Build and lint

```bash
npm run lint
npm run build
```

The production image is built from `Dockerfile`; `next.config.ts` keeps the default Next.js configuration because routing and proxying are handled by Caddy.
