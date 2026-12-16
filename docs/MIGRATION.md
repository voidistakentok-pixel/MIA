# Moving MIA off Render to $0

Target stack. Nothing here needs a paid plan or a card.

| Part | Host | Free tier notes |
|---|---|---|
| Database | [Neon](https://neon.com/) Postgres | 1 GB/project, 100 CU-hours/month, scales to zero, no card |
| API + dashboard | [Zeabur](https://zeabur.com/) (Docker, from GitHub) | Free plan, no card, services auto-sleep when idle |
| Keep-alive gateway | [Cloudflare Workers](https://dash.cloudflare.com/sign-up) (`gateway/`) | Free; cron every 5 min pings `/health` so the API stays warm |
| Dashboard (static) | [Vercel](https://vercel.com/) (`mia/web`) | Free Hobby plan |
| Scheduler + minute bars | GitHub Actions (`scheduler.yml`, `minutes.yml`) | Already in place; only the `MIA_DATABASE_URL` secret changes |

Request path: browser → Vercel (dashboard) → Cloudflare Worker (`gateway/`) → Zeabur (API) → Neon.
The Worker forwards every request unchanged, including `X-API-Key` and WebSocket upgrades.

`mia-database` on Render expires 2027-01-13, so the database moves first. Render stays live until the new stack passes the smoke test. Do not delete anything on Render until the cutover is verified.

## Environment variables

Zeabur (API service):

| Name | Value |
|---|---|
| `MIA_APP_ENV` | `production` |
| `MIA_DATA_DIR` | `/app/data` |
| `MIA_LOG_JSON` | `true` |
| `MIA_DATABASE_URL` | Neon URL, scheme `postgresql+psycopg://…?sslmode=require` |
| `MIA_API_KEY` | Same value as Render's `mia-api` (keeps existing clients working) or a new random value |
| `MIA_CORS_ORIGINS` | `https://<your-vercel-domain>` (comma-separated if several) |
| `MIA_RUN_MIGRATIONS` | `true` (runs `alembic upgrade head` at container start, before uvicorn) |

Vercel build (project root `mia/web`):

| Name | Value |
|---|---|
| `VITE_API_BASE` | `https://mia-gateway.<your-subdomain>.workers.dev` |
| `MIA_WEB_BASE` | `/` (without it the build assumes `/app/`, which the API serves, not Vercel) |

Cloudflare Worker: `ORIGIN_URL` = the Zeabur public URL (`https://<name>.zeabur.app`, no trailing slash).

GitHub Actions secret `MIA_DATABASE_URL`: the same Neon URL as the API.

## Step by step

1. **Neon.** Sign up at https://neon.com/ (no card). Create a project in the region closest to the Render DB (Render dashboard → `mia-database` shows its region). Copy the *direct* (non-pooled) connection string. This becomes `MIA_DATABASE_URL` with the scheme changed to `postgresql+psycopg://` and `sslmode=require`.
2. **Zeabur.** Sign up at https://zeabur.com/ (no card). Create a project, add a service from GitHub → `voidistakentok-pixel/MIA`. Zeabur detects the `Dockerfile` at the repo root. Set the API variables above, generate a public domain, and check `https://<domain>/health/ready` returns 200.
3. **Vercel.** Import the repo at https://vercel.com/new. Set *Root Directory* to `mia/web`, *Build Command* `npm run build`, *Output Directory* `dist`. Set the Vercel build variables above, then deploy.
4. **Cloudflare Worker.** Sign up at https://dash.cloudflare.com/sign-up, then run:
   ```
   cd gateway
   npx wrangler@4.173.1 login
   npx wrangler@4.173.1 deploy --var ORIGIN_URL:https://<zeabur-domain>
   ```
   The cron trigger is in `wrangler.toml`. Check that the Worker's `/health` returns 200.
5. **Set `MIA_CORS_ORIGINS`** on Zeabur to the Vercel URL. Redeploy.
6. **Smoke test** against the Worker and compare with the Render baseline (62/62 GET endpoints, no 5xx):
   ```
   MIA_API_KEY=<key> .venv/bin/python scripts/smoke_endpoints.py https://mia-gateway.<sub>.workers.dev --json /tmp/new.json
   ```
   Open the Vercel URL, enter the API key when asked, and check the dashboard, stock charts and the WebSocket feed.
7. **Database cutover** (a few minutes of ingest downtime):
   1. Disable the `scheduler` and `minutes` workflows in GitHub Actions.
   2. Dump Render: `pg_dump --no-owner --no-acl -Fc "<render-external-url>" > mia.dump`
   3. Restore into Neon: `pg_restore --no-owner --no-acl -d "<neon-url-postgresql>" mia.dump`
   4. Check row counts match, e.g. `psql "<neon-url>" -c "select count(*) from alembic_version"`.
   5. Update the GitHub secret `MIA_DATABASE_URL` to the Neon URL (scheme `postgresql+psycopg://`).
   6. Re-enable both workflows and run each once from the Actions tab.
8. **Verify** scheduler and minute bars: the new rows appear in Neon, and `/api/stocks/AAPL/minutes` returns bars.

## Rollback

- Point the API at Render: set `MIA_DATABASE_URL` on Zeabur and the GitHub secret back to the Render URL.
- Render keeps the database until 2027-01-13 regardless, so no data is lost while the rollback path exists.

## Notes

- **Ephemeral files.** `/app/data` on Zeabur is not persistent. It holds raw payload caches and per-run research JSON. The ingest workflows already use `/tmp`. Research run lists come from the database, but the JSON detail for runs made before the move returns 404. Regenerate by running research again if needed.
- **Free-tier limits to watch.** Neon: 100 CU-hours per project per month. The keep-alive pings `/health`, which does not touch the database, so Neon still suspends when idle. Zeabur free services sleep after inactivity; the first request after a sleep takes a few seconds.
- **Do not touch** the `athletesync` and `athletesync-web` Render services; they are unrelated.
