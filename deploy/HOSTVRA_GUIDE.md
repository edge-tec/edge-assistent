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
   - **Environment Variables:** `APP_MODE=all`, `APP_HOST=0.0.0.0`, `DASHBOARD_PORT=8501`, `API_PORT=8008`
3. In **Hostvra → Domains → Your Domain → Nginx Custom Config**, paste the contents of `deploy/hostvra_nginx.conf` and enable **Let's Encrypt SSL (HTTPS)**.
4. Open your domain in the browser:
   - **Master Dashboard:** `https://yourdomain.com/`
   - **Edge Assistant Pro (Live Voice + Mobile PWA):** `https://yourdomain.com/live`
   - **Health Check:** `https://yourdomain.com/health`
5. Go to **Settings** inside the web dashboard to enter your API keys (`GEMINI_API_KEY`, `PIXABAY_API_KEY`, YouTube OAuth, Facebook/Instagram/WhatsApp/Telegram) — **no manual `.env` editing required!**

---

## Option B: Deploy via Docker on Hostvra

```bash
git clone https://github.com/edge-tec/edge-assistent.git edge-assistant
cd edge-assistant
cp .env.example .env
docker compose up -d --build
```

---

## Optional: Admin 2-Step Security (Recommended on Public Domains)

To enable password + 6-digit Authenticator login on your public Hostvra domain:
```bash
cd edge-assistant
.venv/bin/python -m modules.access setup
```
Make sure `LOCAL_SKIP_AUTH` is NOT set to `true` on your public server.
