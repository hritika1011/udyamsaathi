# Setup

To try the app on your computer, the [README](../README.md) is enough. This page covers the
settings file and the optional services: a hosted database, WhatsApp and team alerts.

## A. Settings file
```bash
cp env.example .env
```
Then fill in the values as you get them in the steps below.

## B. Supabase (database + file storage) — optional for local testing, needed before deploy
1. Create a free project at supabase.com.
2. **SQL Editor** → paste all of `backend/db/schema.sql` → Run.
3. **Storage** → New bucket → name `media`.
4. **Connect** → copy the **Session pooler** connection string into `DATABASE_URL`
   (the direct connection is IPv6-only on the free tier and may not work on your network).
5. **Project Settings → API keys** → copy the project URL to `SUPABASE_URL` and the
   **service role** key to `SUPABASE_SERVICE_KEY`. Keep the service key secret.

## C. WhatsApp Cloud API (to test on a real phone)
1. Go to developers.facebook.com → **My Apps → Create app** → choose the WhatsApp /
   "connect with customers through WhatsApp" use case.
2. **WhatsApp → API Setup**: Meta gives you a free **test number**. Copy the
   **Phone number ID** → `WA_PHONE_NUMBER_ID` and the **temporary access token** →
   `WA_ACCESS_TOKEN`.
3. In the same page, add your team's phones as **recipients** (up to 5) and confirm each
   with the code Meta sends.
4. **App settings → Basic → App secret** → `WA_APP_SECRET`.
5. Choose any password-like string for `WA_VERIFY_TOKEN`.
6. Check the current Graph API version in Meta's docs and set `WA_GRAPH_VERSION`.
   **Shortcut for steps 7–9:** `brew install ngrok`, connect it to a free account, then
   `cd backend && .venv/bin/python scripts/phone_demo.py` starts everything and prints the
   Callback URL and Verify token for step 9 (no `DRY_RUN` change).
7. Set `DRY_RUN=false` in `.env` and start the server.
8. Install **ngrok** (free account at ngrok.com), then
   run `ngrok http 8000` and copy the `https://…` address.
9. **WhatsApp → Configuration → Webhook**: Callback URL = `https://<ngrok-address>/webhook`,
   Verify token = your `WA_VERIFY_TOKEN` → **Verify and save** → subscribe to the
   **messages** field.
10. From your phone, send "hi" to the test number. You should get the language buttons.
11. The temporary token expires in about 24 hours. For a lasting one: **Business Settings →
    Users → System users** → add an admin system user → assign the app → **Generate token**
    with `whatsapp_business_messaging` and `whatsapp_business_management` permissions.

## D. Docker (optional)
The `Dockerfile` hasn't been tried yet. Render builds it during deploy, or install Docker
Desktop and run `docker build backend`.

## E. Telegram alerts when an official source changes (optional)
1. In Telegram, message **@BotFather**, send `/newbot` and copy the token.
2. Create a group for the team and add the bot to it. Send any message in the group.
3. Open `https://api.telegram.org/bot<TOKEN>/getUpdates` and copy `chat.id`. A
   group id starts with `-`.
4. Put both in `.env` as `TEAM_ALERT_TELEGRAM_BOT_TOKEN` and `TEAM_ALERT_CHAT_ID`.

## Project rules
Comments in the code refer to these as "hard rule 1" to "hard rule 8".
1. Free tools only.
2. No secrets in code: everything comes from environment variables.
3. Model names and API versions are settings, not code.
4. Legal facts live only in `backend/app/rules/*.yaml` and the knowledge base.
5. The rules engine decides what applies. The AI only talks and explains.
6. No real personal data in tests, samples or logs. Full Aadhaar numbers are never stored.
7. Tests never call live services.
8. Government portal logins and submissions are never automated.
