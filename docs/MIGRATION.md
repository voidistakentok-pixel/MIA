# Moving MIA off Render to $0

Target stack. Nothing here needs a paid plan.

| Part | Host | Free tier notes |
|---|---|---|
| Database | [Neon](https://neon.com/) Postgres | 0.5–1 GB/project, scales to zero, no card |
| API | [Oracle Cloud Always Free](https://www.oracle.com/cloud/free/) VM (Ubuntu, Docker) | Always Free compute stays free while you keep it within the free shapes. Oracle asks for a card to verify the account; it is not charged for Always Free resources |
| HTTPS for the API | Caddy on the VM + a free [DuckDNS](https://www.duckdns.org/) name | Automatic Let's Encrypt certificate |
| Keep-alive gateway | [Cloudflare Workers](https://dash.cloudflare.com/sign-up) (`gateway/`) | Free; cron every 5 min pings `/health` |
| Dashboard (static) | [Vercel](https://vercel.com/) (`mia/web`) | Free Hobby plan |
| Scheduler + minute bars | GitHub Actions (`scheduler.yml`, `minutes.yml`) | Already in place; only the `MIA_DATABASE_URL` secret changes |

Request path: browser → Vercel (dashboard) → Cloudflare Worker (`gateway/`) → Oracle VM (Caddy → API container) → Neon.
The Worker forwards every request unchanged, including `X-API-Key` and WebSocket upgrades.

`mia-database` on Render expires 2027-01-13, so the database moves first. Render stays live until the new stack passes the smoke test. Do not delete anything on Render until the cutover is verified.

## Environment variables

API container (`/opt/mia/.env` on the VM, used by `docker-compose.oracle.yml`):

| Name | Value |
|---|---|
| `MIA_APP_ENV` | `production` |
| `MIA_DATA_DIR` | `/app/data` (a Docker volume on the VM) |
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

Cloudflare Worker: `ORIGIN_URL` = `https://<name>.duckdns.org` (no trailing slash).

GitHub Actions secret `MIA_DATABASE_URL`: the same Neon URL as the API.

## Step by step

1. **Neon.** Sign up at https://neon.com/ (no card). Create a project in the region closest to the Render DB (Render dashboard → `mia-database` shows its region). Copy the connection string and put it in the local `.env` as `MIA_NEON_URL` (never paste it in chat). Use the *direct* host (no `-pooler` in the hostname): the pooled host ignores the `search_path=public` setting and cannot see the tables. It becomes `MIA_DATABASE_URL` with the scheme changed to `postgresql+psycopg://` and `sslmode=require`.
2. **Oracle VM.** Sign up at https://www.oracle.com/cloud/free/ and create an Always Free instance: *Ubuntu 22.04/24.04*, shape *VM.Standard.A1.Flex* (1 OCPU, 6 GB) or *VM.Standard.E2.1.Micro*. Add your SSH public key. In the VCN security list, open ingress TCP 80 and 443. Then on the VM:
   ```
   ssh ubuntu@<vm-public-ip>
   curl -fsSL https://raw.githubusercontent.com/voidistakentok-pixel/MIA/main/scripts/oracle_bootstrap.sh -o oracle_bootstrap.sh
   sudo bash oracle_bootstrap.sh mia-api.duckdns.org
   ```
   The script installs Docker and Caddy, opens ports 80 and 443 in the VM firewall, and clones the repo to `/opt/mia`. It is safe to re-run. Ports 80 and 443 must also be open in the VCN security list (Oracle console).
3. **DuckDNS.** Sign in at https://www.duckdns.org/, create a subdomain (e.g. `mia-api`) pointing at the VM's public IP.
4. **Start the API.** The file `~/mia-oracle.env` on the Mac has the production values (Neon, API key, keys). Copy it to the VM and run the bootstrap script again:
   ```
   scp -i <ssh-key> ~/mia-oracle.env ubuntu@<vm-public-ip>:/tmp/mia.env
   ssh -i <ssh-key> ubuntu@<vm-public-ip> 'sudo install -m 600 /tmp/mia.env /opt/mia/.env && rm /tmp/mia.env && sudo bash /opt/mia/scripts/oracle_bootstrap.sh mia-api.duckdns.org'
   ```
   Then check it directly on the VM:
   ```
   docker compose -f docker-compose.oracle.yml up -d --build
   curl -s http://127.0.0.1:8000/health/ready   # expect 200
   ```
   `docker-compose.oracle.yml` runs only the `api` service, reads the Neon URL, and uses a `/app/data` volume. It does not start Postgres or the scheduler.
5. **Caddy.** The bootstrap script writes `/etc/caddy/Caddyfile` (`reverse_proxy 127.0.0.1:8000`) and gets the HTTPS certificate. Check `https://mia-api.duckdns.org/health/ready` returns 200.
6. **Vercel.** Import the repo at https://vercel.com/new. Set *Root Directory* to `mia/web`, *Build Command* `npm run build`, *Output Directory* `dist`. Set the Vercel build variables above, then deploy.
7. **Cloudflare Worker.** Sign up at https://dash.cloudflare.com/sign-up, then run:
   ```
   cd gateway
   npx wrangler@4.173.1 login
   npx wrangler@4.173.1 deploy --var ORIGIN_URL:https://mia-api.duckdns.org
   ```
   The cron trigger is in `wrangler.toml`. Check that the Worker's `/health` returns 200.
8. **Set `MIA_CORS_ORIGINS`** on the VM to the Vercel URL. Restart the API container.
9. **Smoke test** against the Worker and compare with the Render baseline (62/62 GET endpoints, no 5xx):
   ```
   MIA_API_KEY=<key> .venv/bin/python scripts/smoke_endpoints.py https://mia-gateway.<sub>.workers.dev --json /tmp/new.json
   ```
   Open the Vercel URL, enter the API key when asked, and check the dashboard, stock charts and the WebSocket feed.
10. **Database cutover** (a few minutes of ingest downtime):
    1. Disable the `scheduler` and `minutes` workflows in GitHub Actions.
    2. Dump Render: `pg_dump --no-owner --no-acl -Fc "<render-external-url>" > mia.dump` (use Postgres 18 client tools; Render runs 18).
    3. Restore into Neon: `pg_restore --no-owner --no-acl -d "<neon-url-postgresql>" mia.dump`
    4. Check row counts match, e.g. `psql "<neon-url>" -c "select count(*) from alembic_version"`.
    5. Update the GitHub secret `MIA_DATABASE_URL` to the Neon URL (scheme `postgresql+psycopg://`).
    6. Re-enable both workflows and run each once from the Actions tab.
11. **Verify** scheduler and minute bars: the new rows appear in Neon, and `/api/stocks/AAPL/minutes` returns bars.

## Rollback

- Point the API at Render: set `MIA_DATABASE_URL` in the VM's `.env` and the GitHub secret back to the Render URL, then restart the container.
- Render keeps the database until 2027-01-13 regardless, so no data is lost while the rollback path exists.

## Notes

- **Ephemeral scheduler files.** The scheduler runs on GitHub Actions, so `/app/data` on the VM only holds the API's own caches. The ingest workflows use `/tmp`. Research run lists come from the database; JSON detail for runs made before the move returns 404 until research is run again.
- **Free-tier limits to watch.** Neon: 100 CU-hours per project per month. The keep-alive pings `/health`, which does not touch the database, so Neon still suspends when idle. Oracle Always Free instances can be reclaimed when idle for long periods; keep the keep-alive running and check the VM monthly.
- **Do not touch** the `athletesync` and `athletesync-web` Render services; they are unrelated.
