# Google sign-in and demo setup

The landing page is public. Workspace access requires a Google account; each account only sees workspaces for which it has a membership. New workspaces belong to their creator. This is a prototype: invitations, role-specific permissions, and an independent security audit are not implemented.

## Configure Google

1. In Google Cloud, configure the OAuth consent screen and create a **Web application** OAuth client. If your consent screen is in testing mode, add your Google account as a test user.
2. Add the exact authorized redirect URI `http://localhost/api/auth/google/callback` for local use. For a public installation use `https://your-domain/api/auth/google/callback`.
3. In your private `backend/.env`, set `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, and `PUBLIC_BASE_URL=http://localhost`. Never commit or share the secret. For deployment set `PUBLIC_BASE_URL=https://your-domain`, set `CADDY_SITE` to your domain, and configure public HTTPS ingress. Use the same domain consistently.
4. Build the images, run `docker compose run --rm --no-deps api alembic upgrade head`, and start the stack with `docker compose up -d`. Open `http://localhost`, choose to enter or create a workspace, and sign in. Without credentials the public landing page works but sign-in remains unavailable.

Google's [OpenID Connect documentation](https://developers.google.com/identity/openid-connect/openid-connect) and [OAuth web-server guide](https://developers.google.com/identity/protocols/oauth2/web-server) describe the provider setup.

Existing demo workspaces are not automatically assigned to a Google account. Preserve the database and arrange an explicit, operator-controlled membership migration after identifying the intended owner; do not assign old workspaces to the first visitor. Existing queued answer-generation jobs without an authenticated requester must be generated again.

Use fictional documents for demonstrations. A real deployment also needs HTTPS, private database and worker networking, backups, usage limits, and a security review. The default Caddy binding is loopback-only.

To explicitly assign a known, currently unclaimed workspace after its intended owner has signed in, run:

```sh
docker compose exec api python -m app.claim_legacy_workspace WORKSPACE_UUID owner@example.com
```

This command refuses workspaces that already have members or emails that do not identify exactly one signed-in Google account. Back up your database first and verify the workspace ID and email before running it.
