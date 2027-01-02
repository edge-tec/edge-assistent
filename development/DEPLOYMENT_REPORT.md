# Deployment Report — Hostvra VPS (`assistent.edgetec.org`)

- **Repository:** `https://github.com/edge-tec/edge-assistent.git` (`main`)
- **Rollback Branch:** `backup/pre-phase-audit-20270102` (commit `d5ffaee`)
- **Database Backup:** `database/video_brain.db.pre_audit_backup` (712 KB, integrity `ok`)
- **Hostvra Server Status (Prior Verified Check at `d5ffaee`):**
  - `GET http://127.0.0.1:8008/health` → `200 OK` (`edge-growth-unified-api`)
  - `systemctl is-active edge-assistant` → `active`
- **Direct SSH Access From Local Agent Environment:** `BLOCKED` (no SSH credentials/keys accessible from local macOS sandbox; agent does not invent or bypass credentials).
- **Required Live Server Sync Command (for final polish commit):**
  ```bash
  cd /var/www/assistent.edgetec.org/public_html && git pull origin main && systemctl restart edge-assistant && curl -fsS http://127.0.0.1:8008/health && echo "" && systemctl is-active edge-assistant
  ```
- **Rollback Procedure (if ever needed):**
  ```bash
  cd /var/www/assistent.edgetec.org/public_html && git checkout backup/pre-phase-audit-20270102 && systemctl restart edge-assistant
  ```
