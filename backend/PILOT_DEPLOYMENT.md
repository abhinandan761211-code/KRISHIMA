# KRISHIMA pilot — deployment runbook

How to put the app in front of a **small group of real users** over HTTPS, on its own
database, with a private video bucket.

There are two deployment targets. On **this** platform use **section 9 (Render)**, which
is the path the repository is now packaged for: one Docker Web Service that serves the
React build and the API from a single HTTPS origin. Sections 2–8 are the equivalent
self-managed VPS path (Caddy/nginx + systemd) and stay valid if the pilot later moves off
Render.

For day-to-day development setup see the main [README](README.md). This file is for
the pilot deployment and the first week of support.

---

## 1. What you are deploying

| Piece | Where it runs | Notes |
| --- | --- | --- |
| API (FastAPI) | server, `127.0.0.1:8000` | Only reachable through the reverse proxy |
| Web app (React build) | `frontend/dist`, served by the proxy | Static files; SPA fallback required |
| PostgreSQL | **its own database for the pilot** | Separate project/database, never shared with dev |
| Supabase Storage bucket | private, `video/mp4`, 25 MB | Service-role key stays in the backend `.env` |

Use a **separate Supabase project (or at least a separate database and bucket)** for
the pilot. Running the pilot on top of the dev database mixes real users' data with
test data, and a dev reset would delete their orders.

---

## 2. Database

1. Create a dedicated pilot database (new Supabase project, or a new database on your
   Postgres server). Do not reuse the dev connection string.
2. Copy the **Session pooler** connection string (port `5432`) from
   *Project Settings → Database*.
3. Put it in the server's `backend/.env` (never in git):

   ```dotenv
   DATABASE_URL=postgresql+psycopg://postgres.<pilot-ref>:<password>@aws-0-ap-south-1.pooler.supabase.com:5432/postgres
   JWT_SECRET_KEY=<48+ random chars, generated on this server>
   ```

   Generate the secret **on the pilot server** so dev and pilot tokens are not
   interchangeable:

   ```bash
   python -c "import secrets; print(secrets.token_urlsafe(48))"
   ```

4. Apply the schema:

   ```bash
   cd backend && source .venv/bin/activate
   unset DATABASE_URL    # make sure no shell override shadows .env
   alembic upgrade head  # -> 0010_pilot_feedback (head)
   alembic check         # -> No new upgrade operations detected.
   ```

5. **Back it up before inviting users.** Supabase takes daily backups on paid plans;
   otherwise schedule a dump:

   ```bash
   pg_dump "$PILOT_DB_URL" -Fc -f /var/backups/krishima-pilot-$(date +%F).dump
   ```

   Test a restore once into a scratch database. A backup you have never restored is a
   guess.

---

## 3. Private video bucket

1. Storage → **New bucket**: name `krishima-videos`, **Private**, file size limit
   **25 MB**, allowed MIME type `video/mp4`.
2. Service-role key and geometry in `backend/.env`:

   ```dotenv
   SUPABASE_URL=https://<pilot-ref>.supabase.co
   SUPABASE_SERVICE_ROLE_KEY=<service-role-key>   # server only
   SUPABASE_STORAGE_BUCKET=krishima-videos
   ```

3. Leave it **private**. Playback uses 5-minute signed URLs; the browser never holds a
   key. If the bucket is public, anyone with a URL can download every farmer's video.

Text posts work without storage; video endpoints answer `503` until it is configured.

---

## 4. HTTPS

The app needs HTTPS for the pilot: the login token is sent on every request, and
browsers refuse camera/microphone APIs (the Hindi voice recorder) on plain HTTP.

### 4a. One server with Caddy (recommended)

Caddy gets and renews certificates automatically.

```bash
# /etc/caddy/Caddyfile
pilot.krishima.example {
    encode gzip

    root * /srv/krishima/frontend/dist
    handle /api/* {
        reverse_proxy 127.0.0.1:8000
    }
    handle /health {
        reverse_proxy 127.0.0.1:8000
    }
    handle {
        try_files {path} /index.html    # SPA fallback for /farmer, /orders/:id, ...
    }
}
```

```bash
sudo systemctl reload caddy
```

### 4b. Nginx with Certbot

```nginx
server {
    listen 443 ssl;
    server_name pilot.krishima.example;

    ssl_certificate     /etc/letsencrypt/live/pilot.krishima.example/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/pilot.krishima.example/privkey.pem;

    client_max_body_size 12m;          # voice clips (10 MB) + multipart overhead

    root /srv/krishima/frontend/dist;
    location / { try_files $uri /index.html; }
    location /api/ { proxy_pass http://127.0.0.1:8000; }
    location /health { proxy_pass http://127.0.0.1:8000; }
}

server {
    listen 80;
    server_name pilot.krishima.example;
    return 301 https://$host$request_uri;
}
```

Then `sudo certbot --nginx -d pilot.krishima.example`.

**Checks after the proxy is up:**

```bash
curl -s https://pilot.krishima.example/health          # {"status":"ok","database":"ok"}
curl -sI https://pilot.krishima.example/orders/1 | head -1   # 200 (SPA fallback, not 404)
```

The `/orders/1` check matters: without the SPA fallback, a reload on any screen other
than `/` returns a white page.

---

## 5. Running the API and the web app

```bash
# API (from the backend directory, as a systemd service in practice)
cd /srv/krishima/backend && source .venv/bin/activate
uvicorn app.main:app --host 127.0.0.1 --port 8000 --workers 2

# Web app: build once per release, the proxy serves the result
cd /srv/krishima/frontend
npm ci && npm run build
```

Keep uvicorn bound to `127.0.0.1`; only the proxy should listen publicly. Check the
startup log — it prints whether the support desk is open:

```
INFO  krishima: Pilot support desk enabled for 1 operator account(s)
WARNING krishima: SUPPORT_OPERATOR_IDS is empty — the pilot support desk is closed ...
```

---

## 6. Support desk access

The support desk is **configuration, not a role**. Add the operator's user id:

```dotenv
SUPPORT_OPERATOR_IDS=7,12
```

1. The operator registers normally (any role).
2. They open the app → profile menu → the id is on `GET /api/v1/users/me`
   (`"id": 7`), or ask the person who created the account.
3. Put that id in `SUPPORT_OPERATOR_IDS` on the server and restart the API.
4. The operator's profile menu now shows **Support**; `/support` opens the desk.

An account that is not listed gets `403` from every `/api/v1/support/*` route and the
**Support** menu item never appears. Remove an id and restart to revoke access.

---

## 7. Onboarding script (one page per role)

Each person registers at `https://pilot.krishima.example/register` and picks one role
(an account may hold more than one). Keep these short — one screen, four steps.

### Farmer

1. Register with **Farmer**. The Farm dashboard opens with one button:
   **Create a crop listing**.
2. Tap it, choose the crop and grade, enter the quantity (kg or quintal — 1 quintal =
   100 kg), the price per kg, your district and the pickup date. Publish.
3. When a buyer requests, **New requests** shows the order. Tap it → **Confirm order**.
4. Tap **Assign a transporter**, search the driver by name, then **Add pickup details**:
   when and where to collect, and any instructions ("call on arrival").
5. After delivery the buyer confirms receipt. If something went wrong they may report a
   problem — you get a notification and reply from the order screen.

### Buyer / Retailer

1. Register with **Buyer** (shopping for yourself) or **Retailer** (reselling).
2. **Find crops** opens the marketplace. Filter by crop and district, check the grade,
   price and available stock.
3. **Request order**: pick a quantity, see the locked subtotal, send it.
4. **My orders** shows the next step for you at all times. When the driver marks it
   delivered, tap **Confirm I received the goods**.
5. Problem? On the order, **Report a problem** → choose delay / short quantity /
   quality / other. The farmer's reply appears in the same place; **Close this issue**
   when you are satisfied.

### Transporter

1. Register with **Transporter**. **View assigned deliveries** lists what a farmer has
   assigned to you.
2. Open a delivery to see the pickup window, address and contact instructions.
3. Use the one big button for each step: **Mark picked up** → **Mark in transit** →
   **Mark delivered**.
4. Finished deliveries move to the bottom with their history.

### Any role: giving feedback

Profile menu → **Give feedback**. Describe what was confusing or where you got stuck;
optionally attach one of **your own** orders. It goes to the pilot team only — it does
not change your order.

---

## 8. The first week

| Check | How |
| --- | --- |
| Service is up | `curl -s https://pilot.krishima.example/health` |
| Nobody is stuck | Support → **Not reviewed** queue, newest first |
| Support load | Support header: unreviewed feedback, open issues, completed orders |
| Order issues | Support → **Order issues** (read-only). Buyers and farmers resolve them on the order screen |
| Certificates | `caddy`/`certbot` renew automatically; confirm the timer is enabled |
| Backups | A dump file from yesterday exists, and one restore has been tested |

Do **not** resolve an order issue from the support desk — it has no controls for that
on purpose. If a buyer or farmer is stuck, guide them to the order screen, or note it
as feedback.

### Known limits for the pilot

- In-app notifications only: no push and no email. Polling runs at 30 s (badge) and
  15 s (farmer orders).
- No password reset — create a new account if someone is locked out, and fix the
  process before a larger pilot.
- Voice listing drafts need `AI_API_KEY`; without it the endpoint returns `503` and the
  farmer types the listing manually.
- The support desk is English-only, like the Phase 5–9 screens; the buyer/farmer flow
  has Hindi.

---

## 9. Render — one Docker Web Service (recommended for the pilot)

The repository ships everything this path needs at its root:

| File | Role |
| --- | --- |
| `Dockerfile` | stage 1 builds the React app (`npm ci && npm run build`), stage 2 installs the API and copies the build to `/app/static` |
| `.dockerignore` | keeps `node_modules`, `.venv`, tests, and **every `.env`** out of the image |
| `render.yaml` | the Blueprint: one `docker` web service, `/health` check, secrets marked `sync: false` |
| `backend/scripts/render-entrypoint.sh` | guard → `alembic upgrade head` → uvicorn on `$PORT` |
| `backend/app/db/pilot_guard.py` | refuses to migrate unless the effective DB is the pilot project |
| `backend/app/main.py` | serves `/static`; client routes fall back to `index.html`, `/api` never does |

### 9.1 Why one service

Both halves share **one HTTPS origin** (`https://krishima-pilot.onrender.com`, or your
custom domain). That removes CORS, keeps the bearer token on one origin, and makes a direct
visit or reload of `/support`, `/orders/14` or `/learn` return the React app instead of a
404. `/api/*` and `/health` are registered before the catch-all, so they always reach
FastAPI; an unknown `/api` path is a JSON `404`, never the HTML shell.

### 9.2 The dedicated Supabase pilot project and private bucket

Do these first, in the Supabase dashboard (they need your account):

1. **Create the project.** Dashboard → **New project** → organisation, name
   `krishima-pilot`, region `ap-south-1` (Mumbai), a strong database password. Note the
   **project reference** — the 20-character id in the project URL
   (`https://supabase.com/dashboard/project/<ref>`). This is `PILOT_DB_PROJECT_REF`.
   Do **not** reuse the dev project.
2. **Copy the database URL.** Project Settings → **Database** → *Connection string* →
   **Session pooler** (port `5432`). Replace the password placeholder and prefix the scheme
   with `postgresql+psycopg://`. That string is `DATABASE_URL`. The direct
   `db.<ref>.supabase.co` host is IPv6-only and will time out from Render.
3. **Create the private bucket.** Storage → **New bucket** → name `krishima-videos`,
   **Public = off**, file size limit **25 MB**, allowed MIME type `video/mp4`.
4. **Copy the service-role key.** Project Settings → **API** → *Project API keys* →
   `service_role`. This is `SUPABASE_SERVICE_ROLE_KEY`; it stays on the server and is used
   only to sign URLs. Also note the project URL → `SUPABASE_URL`.
5. **Enable a backup.** Database → **Backups** (daily on paid plans). A backup you have
   never restored is a guess — restore once into a scratch project.

### 9.3 Deploy on Render

1. **Push the repository** (with `Dockerfile`, `render.yaml`, `.dockerignore` at the root).
2. Render dashboard → **New** → **Blueprint** → connect the GitHub repo → **Apply**.
   Render creates `krishima-pilot` as a Docker web service and prompts for the
   `sync: false` secrets; enter:

   | Key | Value |
   | --- | --- |
   | `DATABASE_URL` | the pilot Session-pooler DSN from 9.2 step 2 |
   | `PILOT_DB_PROJECT_REF` | the pilot project ref from 9.2 step 1 |
   | `SUPABASE_URL` | `https://<pilot-ref>.supabase.co` |
   | `SUPABASE_SERVICE_ROLE_KEY` | the `service_role` key from 9.2 step 4 |
   | `AI_API_KEY` | optional; leave empty to keep voice drafts returning `503` |
   | `SUPPORT_OPERATOR_IDS` | **leave empty on the first deploy** (see 9.5) |

   `JWT_SECRET_KEY` is generated by Render (`generateValue: true`) and never leaves it.

3. **Watch the first build log.** It must show, in this order:
   `[entrypoint] validating data directory` → a redacted `[guard] effective database: …`
   → `[guard] target verified: pilot project 'abc***'` → `alembic upgrade head`
   (`Running upgrade … -> 0010_pilot_feedback`) → `Application startup complete`.
4. **Health check.** Render marks the service live only when `GET /health` returns
   `{"status":"ok","database":"ok"}`.

### 9.4 Required environment variables (complete list)

| Variable | Required | Purpose |
| --- | --- | --- |
| `DATABASE_URL` | yes | Pilot Session-pooler DSN (`postgresql+psycopg://…`) |
| `PILOT_DB_PROJECT_REF` | yes | Project ref the effective connection must match before Alembic runs |
| `JWT_SECRET_KEY` | yes | 48+ chars; generated by Render |
| `SUPPORT_OPERATOR_IDS` | after 9.5 | Comma-separated user ids allowed on `/support` and `/api/v1/support/*` |
| `SUPABASE_URL` | for video | Pilot project URL |
| `SUPABASE_SERVICE_ROLE_KEY` | for video | Server-only key used to sign upload/playback URLs |
| `SUPABASE_STORAGE_BUCKET` | no (`krishima-videos`) | Bucket name set by `render.yaml` |
| `ENVIRONMENT` | no (`pilot`) | Set by `render.yaml`; the guard refuses `local`/`test` |
| `PORT` | injected by Render | The container binds `0.0.0.0:$PORT` |
| `FRONTEND_DIST_DIR` | set in the image | `/app/static`; FastAPI serves the SPA from it |
| `AI_PROVIDER`, `AI_API_KEY` | no | Voice listing drafts; without a key the endpoint returns `503` |

Never put a `.env` in the image or a secret in `render.yaml`; `.dockerignore` excludes
`.env*` and the Blueprint uses `sync: false` / `generateValue`.

### 9.5 The operator id (first boot, then redeploy)

The guard refuses a database that is not the pilot, so it needs `PILOT_DB_PROJECT_REF` and
`DATABASE_URL` from the very first boot. `SUPPORT_OPERATOR_IDS` is different: the operator
registers **on the deployed service**, so their id cannot be known before it exists. The
entrypoint therefore starts with it empty (the app logs *“the pilot support desk is closed
to every account”*).

1. Open `https://<service>.onrender.com/register`, create the operator account (any role).
2. `GET https://<service>.onrender.com/api/v1/users/me` with that account's token →
   `"id": N` (or read it from the profile menu).
3. Render → the service → **Environment** → set `SUPPORT_OPERATOR_IDS=N` → **Save**
   (Render redeploys automatically).
4. The operator's menu now shows **🛟 Support** and `/support` opens; every other account
   gets `403` from `/api/v1/support/*`.

### 9.6 Rolling out a new revision

Push to the branch Render tracks. The image rebuilds; the entrypoint re-runs the guard and
`alembic upgrade head` (forward only — never a downgrade) before serving traffic. Roll back
with Render → **Deploys** → *Rollback*; if a release added a migration, roll the database
back deliberately with `alembic downgrade`, never as part of a deploy.
