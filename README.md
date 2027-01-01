# Autonomous Self-Learning AI Video & Growth Engine

Modular Python 3.11+ system designed to run **24/7 on an Ubuntu Linux VPS**. It autonomously discovers viral topics, generates watermark-free Short (45–60s) and Long (4–6 min) videos, publishes to YouTube and Facebook, pulls 24h–72h analytics, self-corrects future scripts via a persistent SQLite learning brain (`video_brain.db`), and replies to YouTube/Facebook comments & DMs in real time while mining viewer suggestions.

---

## Project Structure

```text
.
├── config/
│   └── settings.py           # .env loader, channel niche settings, rotating file logger (logs/app.log)
├── database/
│   ├── schema.sql            # 5-table SQLite schema (videos, analytics_snapshots, ai_learnings, viewer_suggestions, interaction_logs)
│   └── db.py                 # Clean repository pattern (easy to swap to PostgreSQL)
├── modules/
│   ├── gemini_client.py      # Resilient google-genai structured JSON wrapper with retries & model fallback
│   ├── topic_hunter.py       # pytrends + YouTube Data API + pending viewer_suggestions viral scorer
│   ├── script_generator.py   # Short & Long scriptwriter injecting latest 10 active ai_learnings rules
│   ├── media_engine.py       # Pexels/Pixabay clips + pluggable TTS (EdgeTTS / LocalTTS) + SRT + BGM + FFmpeg MP4
│   ├── publisher.py          # YouTube Data API v3 & Meta Graph API uploader (respects DRY_RUN=true)
│   ├── analytics_fetcher.py  # 24h-72h metrics collector (YouTube Analytics API + Meta Graph API)
│   ├── feedback_loop.py      # Self-correction engine (CTR < 4%, Retention < 40%, WIN replication -> ai_learnings)
│   └── community_bot.py      # YT comment polling + FB webhook replies with 30-60s anti-spam delay & suggestion mining
├── api/
│   └── webhooks.py           # FastAPI + Uvicorn server for Meta Webhook GET verification & POST comment/DM events
├── ui/
│   └── dashboard.py          # Streamlit dashboard (triggers, charts, ai_learnings toggles, suggestions, logs)
├── deploy/
│   ├── crontab.txt           # Production cron schedule (daily video, weekly long, 15m community, 6h analytics)
│   ├── growth-api.service    # systemd unit for FastAPI webhook server (port 8008)
│   └── growth-dashboard.service # systemd unit for Streamlit dashboard (port 8501)
├── main_pipeline.py          # End-to-end daily CLI runner (--mode daily | analytics | community)
├── tests/                    # Offline regression tests
├── .env.example
└── requirements.txt
```

---

## Local Quick Start & DRY_RUN Test

1. **Install dependencies:**
   ```bash
   python3 -m venv .venv
   source .venv/bin/activate
   pip install --upgrade pip
   pip install -r requirements.txt
   ```

2. **Configure `.env` (use `DRY_RUN=true` for tests):**
   ```bash
   test -f .env || cp .env.example .env
   # Add GEMINI_API_KEY and PEXELS_API_KEY or PIXABAY_API_KEY
   ```

3. **Run offline tests and enroll the single administrator** from a private terminal in the project directory.

   ```bash
   python -m unittest discover -s tests
   python -m modules.access setup
   python start_hostvra.py
   ```

   Choose a unique password of at least 12 characters. Add the displayed secret to an authenticator as a time-based account with six digits, SHA1 and a 30-second period. Confirm the current code and use a fresh code for each login. Never send the secret in chat. The setup command runs once. For Docker run `docker compose exec edge-growth-engine python -m modules.access setup` after startup. Keep the credentials volume private and persistent. Local recovery uses `python -m modules.access reset`. Use `python -m modules.access revoke-all` to revoke tokens.

4. Open [Dashboard](http://localhost:8501) or [Live Voice](http://localhost:8008/live). Both require login. The launcher starts the API, dashboard and one worker. If using separate processes, start `python worker.py` once from the same directory. Set VOICE_API_URL to your trusted HTTPS API origin for remote use. For separate origins set CORS_ORIGINS to the dashboard origin. Serve remote traffic over HTTPS and proxy /auth/ as in deploy/hostvra_nginx.conf.

### API access

POST JSON to `/auth/login` with string fields `password` and `code`. Use the returned `access_token` in `Authorization: Bearer <token>` for up to eight hours. POST to `/auth/logout` to revoke it. Five failed login attempts with well-formed codes block login for five minutes. Basic health probes, PWA assets and verified webhooks remain available. Instagram ingestion links are restricted to one file for one hour. Keep URLs out of shared logs. Use authenticated `GET /health/details` for worker, disk, database and queue status.

### Edge Assistant voice controls

- Open /live in an authenticated tab on localhost or HTTPS. Enable Hey Edge, allow microphone access and say “Hey Edge”. Wait for the listening indicator before speaking the command. Wake listening requires browser speech recognition and may use the browser provider's online service. It is off by default. Stop ends live capture. Enable wake again to rearm. Interrupt by speaking during playback, pressing Space outside input fields, or using the hand button.
- The browser probes the authenticated API after a disconnect with a 1–30 second backoff. It never replays the previous command. Interrupt stops client playback and capture of the old turn. Check pending actions if the server has already processed a tool call.
- Optional conversation recall keeps up to 100 text exchanges in the active database, drawn from the last 30 days. Streaming voice turns can have a placeholder in place of the spoken question. Clearing conversation history leaves explicitly saved business facts and existing database backups intact. The worker purges expired entries.
- Settings & Keys accepts a trusted OpenAI-compatible base URL ending in /v1, model ID and optional key. HTTPS or local loopback only. This is disabled until configured. Text fallback sends the current question only. Setting a transcription model allows the current recording to be sent to /audio/transcriptions, then its transcript to /chat/completions. No tools run through this provider. Its charges are separate from the Gemini meter.
- Voice requests for video production, ledger entries, Facebook publishing and Telegram delivery require a five-minute confirmation card. For API clients, list GET /voice/approvals and POST a JSON boolean field named approve to /voice/approvals/{id}. Only one decision is accepted per card. Other dashboard workflows and scheduled publishing keep their existing controls.
- Offline tests use `python -m unittest discover -s tests` and `node tests/live_controls.cjs` with the project environment activated.

### Video Calendar

1. In Video Studio, select **Render locally for Video Calendar** to prepare a file without publishing. The existing quick-publish path remains available. The unified renderer indexes the MP4, records stock IDs and source pages when available, and picks a JPEG cover from five sampled frames. Use **Inspect all local videos** for earlier files. Covers live under `output/.covers/`.
2. Check dimensions, frame rate, audio, repeated frames, exposure and uniform areas. The score is a heuristic. Exact matches use the entire file. Visual similarity compares five frame fingerprints at corresponding times. This can miss cropped or re-edited copies and can flag similar scenes. Only indexed local videos are compared.
3. Review source permissions. Enter an ownership or license reference for the scheduled file. Locally flag a restricted video, recorded stock clip or soundtrack to hold matching automated renders and prevent calendar delivery. These checks cannot establish copyright ownership or query third-party Content ID systems. Previous imports may have no source information. Existing manual upload tools have their own controls.
4. Select named Facebook Pages or YouTube channels. Additional accounts use per-account token files in the private credentials volume. Use an authorized YouTube user JSON for each channel with upload, channel read and analytics permissions. Facebook requires a Page access token. The worker checks YouTube channel identity before uploading. Cover attachment is best effort. Check platform processing and thumbnail status after publishing.
5. Choose a time zone, date and time. Calendar entries default to test only. An explicit live selection also requires `DRY_RUN=false`. Each destination has its own job. The worker must be running. An offline worker can catch up for 15 minutes. Later deliveries fail without posting. Cancel and schedule a new date for changes. Check review jobs against platform history before republishing. Disabling or removing a named account cancels its pending deliveries.
6. Queued render retries reuse a saved script and completed scene files whose checksums still match. Scheduled delivery runs independently of rendering. Script guidance uses the most recent retention sample for each of up to 30 uploads of the same format with at least 10 views and positive retention. No history means no retention-based prompt adjustment.

### System & Jobs

- The dashboard checks local health every ten seconds. Worker heartbeat expires after 30 seconds. It does not verify external provider credentials.
- Batch videos and live voice video requests use the durable queue. The worker generates scripts, videos, local reports or snapshots one at a time. Quick Generate and direct editor actions remain synchronous. A queued dry run cannot switch to live publishing. Dry runs may still consume Gemini tokens.
- Failed queued work retries after 30 and 60 seconds, up to three attempts. Cancel pending jobs or retry failed ones from the dashboard. For review jobs, check the saved file and platform history before resubmitting. A worker restart also puts interrupted publishing in review.
- Enter per-model USD rates per million tokens before use. Estimates use reported Gemini SDK input and output tokens, including reported thinking tokens. A streamed call counts once. Missing prices or counts remain unpriced. Provider billing may differ. Prompts and responses are excluded from the usage table.
- The worker verifies SQLite backups on startup and every 24 hours, retaining the newest seven under `database/video_brain.db.backups/` by default. Manual backups count toward retention. Copy backups off-host separately. Files, credentials and .env are outside these snapshots. To recover, stop the worker, services and cron, preserve the current database and its WAL/SHM files separately, copy a verified snapshot to DB_PATH and inspect pending jobs before restarting the worker. Old snapshots can contain jobs already completed since the backup.

---

## Ubuntu 22.04 / 24.04 VPS 24/7 Deployment Guide

### 1. Install system packages
```bash
sudo apt update && sudo apt install -y \
  python3 python3-venv python3-pip ffmpeg util-linux fonts-noto-core nginx certbot python3-certbot-nginx
```

### 2. Deploy code & create virtual environment
```bash
sudo mkdir -p /opt/ai-growth-engine
sudo chown "$USER":"$USER" /opt/ai-growth-engine
# Copy repository files into /opt/ai-growth-engine, then:
cd /opt/ai-growth-engine
python3 -m venv .venv
.venv/bin/pip install --upgrade pip
.venv/bin/pip install -r requirements.txt
```

### 3. Configure `.env` and test in DRY_RUN
```bash
test -f .env || cp .env.example .env
nano .env   # Fill in API keys; keep DRY_RUN=true for initial verification
chmod 600 .env
.venv/bin/python -m unittest discover -s tests
.venv/bin/python -m modules.access setup
```

### 4. Install and enable `systemd` services (FastAPI Webhooks + Streamlit Dashboard)
```bash
sudo cp deploy/growth-api.service /etc/systemd/system/
sudo cp deploy/growth-worker.service deploy/growth-dashboard.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now growth-api.service growth-dashboard.service growth-worker.service
sudo systemctl status growth-api.service growth-dashboard.service growth-worker.service
```

### 5. Expose Meta Webhook over HTTPS (required by Meta Graph API)
Configure Nginx to reverse-proxy `https://your-domain.com/webhook` → `http://127.0.0.1:8008/webhook`, obtain a free Let's Encrypt certificate via `sudo certbot --nginx -d your-domain.com`, and enter your callback URL + `META_WEBHOOK_VERIFY_TOKEN` in the Meta App Dashboard.

### 6. Activate 24/7 Cron Schedule
```bash
crontab deploy/crontab.txt
crontab -l
```

Once verified in `DRY_RUN=true`, set `DRY_RUN=false` in `.env` and restart the services:
```bash
sudo systemctl restart growth-api.service growth-dashboard.service growth-worker.service
```
