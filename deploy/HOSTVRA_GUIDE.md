# Hostvra Panel (`hostvra.com`) Deployment Guide — Edge Assistant Pro

Deploy **Edge Assistant Pro** (Master Dashboard `:8501` + Unified FastAPI & Live Bangla Voice PWA `:8008`) directly from GitHub on **Hostvra Panel**.

---

## Cloud Phase 1

Use one always-on Linux host with persistent local disk, Python subprocesses and a reverse proxy. This SQLite build needs one worker process. Keep the code and secrets outside the public document root. A request-only or sleeping web plan cannot run the scheduler reliably.

For the packaged release extract the archive in a new private directory, enter the extracted project and skip the Git clone steps below. Use the existing-installation procedure for upgrades. The archive does not include your accounts, credentials, jobs or media. The Git branch may differ from your release.

## Option A: Deploy via Hostvra Git / SSH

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
docker compose build
# Fresh installation only
docker compose run --rm edge-growth-engine python -m modules.access setup --2fa
docker compose up -d
docker compose exec edge-growth-engine python -m modules.cloud_runtime
```

---

## Optional: Admin 2-Step Security (Recommended on Public Domains)

To enable password + 6-digit Authenticator login on your public Hostvra domain:
```bash
cd edge-assistant
.venv/bin/python -m modules.access setup --2fa
```
Make sure `LOCAL_SKIP_AUTH` is NOT set to `true` on your public server.

### Phase 2 personal voice on Ubuntu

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

## Running the cloud release

Keep DRY_RUN=true until the owner and publishing accounts are ready. Configure approved providers in Settings. For new installs use credentials/youtube_token.json. If upgrading from yt_token.json, copy it privately and update YOUTUBE_TOKEN_FILE before replacing the container. Protect .env and credentials and keep a separate private backup of all persistent data.

- The recommended startup command is `.venv/bin/python start_hostvra.py` with APP_MODE=all. Configure the hosting panel to restart this parent after reboot. The parent restarts only a failed child, with delays of 2 to 60 seconds. It also checks for three successive unhealthy probes after a 90-second startup grace period.
- APP_MODE=api, dashboard or worker starts only that component. When upgrading split deployments, start exactly one separate worker. Avoid running the bundled launcher and the separate systemd units together. Use one shared local application directory. Default schedule time is Asia/Dhaka.
- Check `/health` for API liveness and `/health/ready` for SQLite, worker and scheduler readiness. The latter returns 503 until heartbeats arrive. Use `.venv/bin/python -m modules.cloud_runtime` from the project directory to verify all services. These checks do not call AI providers.
- The dashboard's Integration Health panel can schedule active model, media, voice and account checks. EDGE_PROBE_INTERVAL_MINUTES defaults to 0. Enabling it uses provider quota even in dry run. The minimum interval is 15 minutes. Check the timestamp of previous results. A passing health endpoint does not prove model access.
- Use the integration dashboard to set rolling request limits. Task provider dollar amounts are estimates per provider, not a billing guarantee. Enforce actual spending limits with the provider as well. Keep any unwanted providers unconfigured. Cloud-only requests will wait or fail when all configured services are unavailable.
- Below 8 GiB the task pool uses one worker per queue. For the optional Linux fallback install Ollama on the same host and run `bash deploy/install_inhouse_ai.sh auto` to choose a starting model by RAM and test generation. This downloads a model. Enable it in Settings after a successful test. The model choice is a starting point for load testing, especially with video rendering.
- In Docker use `docker compose --profile local-ai up -d` and `docker compose exec ollama ollama pull qwen2.5:3b` for the optional service. Set the in-house endpoint to `http://ollama:11434/v1` and the model to the downloaded name. Verify generation in Integration Health. Keep port 11434 private. Include the profile on subsequent startup. The local model supports text fallback. Online research, external TTS and publishing still need their services.
- To check the scheduled path, queue a local learning report in Task & Failover Hub. Confirm a completed report before enabling recurring tasks. Keep external delivery disabled during recovery drills.

## Phase 2 verification

Use HTTPS. The cloud launcher requires an owner profile before personal microphone requests, including authenticated sessions. The local dashboard and API must share the same DB_PATH and persistent database directory. The profile is a separate .speaker file beside the application database. Keep it private and include it in protected recovery procedures. Enrollment stores a speaker representation. Do not use demonstration clips as the owner.

For native Linux follow the Phase 2 setup above. For Docker build the updated image, then run the following in the project directory while idle.

```bash
docker compose run --rm edge-growth-engine bash deploy/hostvra_voice.sh --container
docker compose up -d --force-recreate edge-growth-engine
```

The voice_runtime volume keeps the Python environment and model files. Reinstall the voice environment if the base Python version changes. This step downloads CPU packages and models. Check model files and test Bengali transcription under Assistant before enabling STT_PROVIDER=local. The default auto setting can forward audio to external AI after verification. Selecting local Whisper sends speech to the application server for transcription. Only the transcript enters the assistant pipeline, where text and replies can reach configured AI and speech providers. A missing local recognizer stops the request. The browser still needs connectivity to the server.

1. Under Assistant record two different 10–30 second samples, accept storage and set the owner PIN. Strict mode checks speaker and PIN on each cloud turn. In challenge mode a matching speaker can read five fresh digits instead. A PIN still requires a voice match on cloud.
2. Test a fresh voice sample, then try the diagnostic digit challenge within 90 seconds. Also test an unrelated speaker and a mixed recording. Speaker grouping is heuristic. A successful diagnostic does not authorize a command or certify spoof resistance.
3. Voice settings offers server Whisper, noise suppression, interruption, continuous or single-turn listening and guest questions. The guest path only handles time, date and help. Keep the admin session under your control. It is not a guest account.
4. Save pronunciation overrides as one term = spoken form per line. They affect synthesized speech, not displayed text or tool inputs. Verify an example and remove it by deleting the line.

## Phase 4 project planner

Keep the worker running with the same persistent database and timezone as the dashboard. Use TZ=Asia/Dhaka for Bangladesh. In Task Center, enter a project name, writing goal and deadline. Submission queues three AI stages immediately. Each may consume provider quota. The deadline ranks queued steps automatically and replaces manual priority changes on those steps. Reusing the same project, goal and deadline returns the same chain.

The planner posts a local briefing on the first worker tick at or after 08:00 each day and reminders within 24 hours of the deadline and after expiry. A late start produces the current briefing only. Recurring task schedules use run_once or skip according to their missed-run setting. Check the project table after a refresh. Review the final text before acting on it. Checks for missing, short or repeated outputs cannot certify factual accuracy.

Emergency Stop blocks new queue claims and pauses planner dispatch. Already submitted third-party requests may finish. Check outstanding work before clearing the stop. After interruption allow the worker lease to expire for recovery. A provider call interrupted before checkpoint storage may be repeated.
