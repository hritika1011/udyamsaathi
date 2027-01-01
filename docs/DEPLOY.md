# Deploying UdyamSaathi (all free tiers)

| Part | Where | Free plan limits worth knowing |
|---|---|---|
| Backend (FastAPI, Docker) | **Render** web service | Sleeps after ~15 min idle; the first request then takes ~1 min |
| Journey page (Next.js) | **Vercel** (Hobby) | Fine for a demo |
| Database + knowledge base | **Supabase** (Postgres + pgvector) | Projects pause after ~1 week idle: open the dashboard to wake it |
| Daily jobs (reminders, source watch) | **GitHub Actions** | Scheduled runs can start a few minutes late |
| Messages | **Meta WhatsApp Cloud API** test number | Max 5 recipient numbers; temporary token lasts ~24 h |

None of these need a credit card for the free plan when this was written. If a sign-up
page asks for one, stop and ask the team first (SETUP.md, project rule 1).

Do the steps in order. Each step says what you should see.

## 0. Before you start
1. Finish `docs/SETUP.md` → A, B, C (settings file,
   Supabase, WhatsApp) and the Phase 2 LLM keys. Test locally first.
2. Check for secrets: `cd backend && .venv/bin/python scripts/check_secrets.py`
   → `✓ No secrets found.` Make sure `.env` is not committed (`.gitignore` covers it).
3. Put the repo on GitHub (a private repo is fine).

## 1. Database (Supabase)
1. SQL Editor → paste all of `backend/db/schema.sql` → Run (safe to re-run).
2. Build the knowledge base **into Supabase** from your computer (the server has no
   local file; the Docker image sets `KNOWLEDGE_LOCAL_FILE=""`):
   ```bash
   cd backend
   DATABASE_URL="<session pooler URL>" .venv/bin/python -m app.rag.ingest
   DATABASE_URL="<session pooler URL>" .venv/bin/python -m app.rag.ingest --list
   ```
   You should see the sources with chunk counts.
3. Use the **Session pooler** URL everywhere (Render has no IPv6, and the direct
   connection is IPv6-only).

## 2. Backend on Render
1. render.com → sign up with GitHub (free) → **New → Blueprint** → pick the repo.
   Render reads `render.yaml` (a free Docker web service in Singapore with `/health`
   checks).
2. Fill in the values it asks for (copy them from your `.env`). For now, set
   `APP_BASE_URL` to the address Render shows (e.g. `https://udyamsaathi.onrender.com`)
   and `WEB_BASE_URL` to `http://localhost:3000`; you'll fix it in step 3.
   `DRY_RUN` is already `false`. `CRON_SECRET` is generated for you: copy it from the
   service's **Environment** tab for step 5.
3. Wait for the first deploy (~5 min). Then open `https://<your-service>/health`
   → `{"ok":true}`. If the deploy fails, open **Logs**: a missing or invalid setting is
   named there.
4. Not using the blueprint? New → Web Service → the repo → Runtime **Docker**, Root
   directory `backend`, Instance type **Free**, Health check path `/health`, then add the
   variables from `env.example` by hand.

## 3. Journey page on Vercel
1. vercel.com → sign up with GitHub (Hobby, free) → **Add New → Project** → the repo.
2. **Root directory: `web`**. Framework: Next.js (detected).
3. Environment variables:
   - `NEXT_PUBLIC_API_BASE_URL` = the Render address (no trailing slash);
   - `NEXT_PUBLIC_WA_NUMBER` = the bot's WhatsApp number, digits only (optional).
4. Deploy. Copy the address (e.g. `https://udyamsaathi.vercel.app`).
5. Back on Render → Environment → set `WEB_BASE_URL` to that address → Save (it
   redeploys). The page may only call the API from this address (CORS).

## 4. Meta webhook → Render
1. developers.facebook.com → your app → **WhatsApp → Configuration → Webhook → Edit**.
2. Callback URL: `https://<your-service>.onrender.com/webhook`. Verify token: your
   `WA_VERIFY_TOKEN`. Wake the server first (open `/health`), then **Verify and save**.
3. Make sure the **messages** field is subscribed.
4. From a recipient phone, send "hi" → the language buttons arrive.
5. Use a **permanent system-user token** for `WA_ACCESS_TOKEN` (SETUP.md → C step 11);
   the temporary one stops working after ~24 h.

## 5. Daily jobs on GitHub Actions
Repository → Settings → Secrets and variables → Actions:
- secrets: `CRON_SECRET` (from Render), `DATABASE_URL`, `GEMINI_API_KEY`,
  `TEAM_ALERT_TELEGRAM_BOT_TOKEN`, `TEAM_ALERT_CHAT_ID`;
- variables: `BACKEND_URL` (Render address, no trailing slash), `GEMINI_MODEL`,
  `GEMINI_EMBED_MODEL`.

Then Actions → **Reminders** → Run workflow → it ends with a line like
`{"reminders":{...},"notices":{...}}`. Actions → **Source watch** → Run workflow → it
lists the sources it checked.

## 6. After deploying
- Run the golden path in `docs/TESTING.md` → 10E on a real phone.
- Prepare the demo number: `scripts/seed_demo.py`.
- `DRY_RUN=false` turns off every `/dev/*` helper (they return 404). That's expected.

## Updating
Push to the main branch: Render and Vercel redeploy by themselves. If you change
`backend/db/schema.sql`, run it again in Supabase. If you change
`backend/knowledge/sources.yaml`, run the ingest again (step 1.2).

## If something goes wrong
| What you see | Likely cause |
|---|---|
| No reply at all | Server asleep (wait 1 min, send again), the webhook URL is wrong, or the token expired. Check Render → Logs |
| `403` in the logs for `POST /webhook` | `WA_APP_SECRET` doesn't match the Meta app ("Bad signature") or isn't set |
| Meta "Verify and save" fails | Server asleep, or `WA_VERIFY_TOKEN` differs |
| Message to a phone fails with "recipient not in allowed list" | Add it under WhatsApp → API Setup → recipients (max 5) |
| Journey page says it can't load | `NEXT_PUBLIC_API_BASE_URL` wrong, or `WEB_BASE_URL` on Render doesn't match the Vercel address |
| "Sorry, that took too long" | An LLM was slow; raise `MESSAGE_TIMEOUT_SECONDS` a little, or check the LLM quota |
| Answers don't use the knowledge base | The ingest wasn't run against Supabase (step 1.2) |
