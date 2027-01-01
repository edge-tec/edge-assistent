# Hostvra Panel (`hostvra.com`) Deployment Guide — Edge Assistant Pro

Deploy **Edge Assistant Pro** (Master Dashboard `:8501` + Unified FastAPI & Live Bangla Voice PWA `:8008`) directly from GitHub on **Hostvra Panel**.

---

## Option A: Deploy via Hostvra Git / SSH (Fastest — 2 Minutes)

1. SSH into your Hostvra server (or open **Hostvra Terminal**):
   ```bash
   git clone https://github.com/edge-tec/edge-assistent.git edge-assistant
   cd edge-assistant
   bash deploy/hostvra_install.sh
   ```
2. Set your Hostvra Python App startup file to:
   - **Application Root:** `/home/YOUR_USER/edge-assistant`
   - **Startup File:** `start_hostvra.py`
   - **Python Binary:** `.venv/bin/python`
   - **Environment Variables:** `APP_MODE=all`, `APP_HOST=127.0.0.1`, `LOCAL_SKIP_AUTH=false`, `DASHBOARD_PORT=8501`, `API_PORT=8008`
3. Set up the admin account before opening public access. Run `.venv/bin/python -m modules.access setup --2fa` on a fresh install. Keep existing accounts during updates.
4. In **Hostvra → Domains → Your Domain → Nginx Custom Config**, paste the contents of `deploy/hostvra_nginx.conf` and enable **Let's Encrypt SSL (HTTPS)**.
5. Open your domain in the browser:
   - **Master Dashboard:** `https://yourdomain.com/`
   - **Edge Assistant Pro (Live Voice + Mobile PWA):** `https://yourdomain.com/live`
   - **Health Check:** `https://yourdomain.com/health`
6. Go to **Settings** inside the web dashboard to enter your API keys (`GEMINI_API_KEY`, `PIXABAY_API_KEY`, YouTube OAuth, Facebook/Instagram/WhatsApp/Telegram) — **no manual `.env` editing required!**

---

## Option B: Deploy via Docker on Hostvra

```bash
git clone https://github.com/edge-tec/edge-assistent.git edge-assistant
cd edge-assistant
test -e .env || (umask 077 && cp .env.example .env)
docker compose up -d --build
```

---

## Optional: Admin 2-Step Security (Recommended on Public Domains)

To enable password + 6-digit Authenticator login on your public Hostvra domain:
```bash
cd edge-assistant
.venv/bin/python -m modules.access setup --2fa
```
Make sure `LOCAL_SKIP_AUTH` is NOT set to `true` on your public server.

### Optional Bangla voice on Ubuntu

After installing Edge, run `bash deploy/hostvra_voice.sh` as the non-root
app account from the project root. Use a private app directory outside the web
root. The installer needs FFmpeg, python3-venv and outbound package/model access.
It installs a separate CPU environment, multilingual Whisper Small and the
speaker encoder. It checks model loading on silence before updating the three
voice paths in .env. It does not restart services. Reload the Edge API and
dashboard after setup. Use HTTPS for browser microphone access.

Guest questions and spoken challenge audio reach this host. Inference uses
local files, two Torch threads and one inference at a time per model file.
An installer smoke test does not measure recognition accuracy. Check Bengali
speech, CPU, memory and website latency before enabling routine use.

### Updating an existing installation

Identify the active application directory, account, process manager and DB_PATH before copying files. Stage the source archive in a new private directory outside the web root. Keep the existing code and virtual environment for rollback. Do not overwrite the server's .env, credentials, owner profile, custom topics or media.

1. Check for running or queued jobs in System & Jobs. Pause schedules and stop the existing services when idle. Preserve the server database and its WAL/SHM files, configuration, credentials and media separately.
2. Validate a server worker snapshot with the new code. For a recovery drill use a new file in a private directory.
   ```bash
   python3 -m modules.snapshots "$SNAPSHOT" --copy-to "$PRIVATE_DIR/recovery-test.db"
   ```
3. Build the staged environment as the app account. Run tests against isolated data before attaching production data. Confirm LOCAL_SKIP_AUTH=false and the correct persistent storage paths. Start only one worker.
4. Check /health, /_stcore/health and the worker heartbeat. Check /integrations/status returns 401 without credentials. If checks fail, stop the staged services, revert to the previous release and inspect pending deliveries before restarting. Never replay a restored queue without reviewing completed uploads.

### Facebook delivery

On startup, start_hostvra.py creates a random META_WEBHOOK_VERIFY_TOKEN in the project .env if the configured value is empty or the example placeholder. Existing configured values are retained. The server needs write access to the project configuration for initial setup. In the authenticated dashboard, open Settings and reveal Meta Webhook Verify Token privately. Enter the same value in Meta Developers for the public HTTPS callback ending in /webhook. Keep META_APP_SECRET separate for signed POST events. Avoid logging query strings for this callback in reverse proxy access logs.

Keep API and worker on the same SQLite file. Polling checks recent inbound messages since the last Page response and comments in a rolling 24-hour window. Older feed and conversation pages rotate in batches using saved Graph cursors. Dry run disables polling and direct voice sends. If Meta delivery is uncertain, System & Jobs lists the event for manual inspection. Check the Page or inbox before replying manually. Restarting the worker does not resend uncertain deliveries.
