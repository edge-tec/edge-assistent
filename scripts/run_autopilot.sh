#!/usr/bin/env bash
# Hands-free Ubuntu VPS Cron wrapper for the Autonomous Viral Autopilot.
# Usage:
#   Daily full cycle (08:00 AM):     /opt/ai-video-pipeline/scripts/run_autopilot.sh daily
#   Real-time community (*/15 min):  /opt/ai-video-pipeline/scripts/run_autopilot.sh community

set -euo pipefail

MODE="${1:-daily}"
PROJECT_DIR="${PROJECT_DIR:-/opt/ai-video-pipeline}"
VENV_PYTHON="${PROJECT_DIR}/.venv/bin/python"
LOG_DIR="${PROJECT_DIR}/logs"
LOCK_FILE="/tmp/ai_autopilot_${MODE}.lock"

mkdir -p "${LOG_DIR}"
LOG_FILE="${LOG_DIR}/autopilot_${MODE}_$(date +%Y-%m-%d).log"

cd "${PROJECT_DIR}"

# src.config reads .env as data through python-dotenv.
exec 200>"${LOCK_FILE}"
if ! flock -n 200; then
  echo "[$(date -Iseconds)] Autopilot (${MODE}) already running; skipping." >> "${LOG_FILE}"
  exit 0
fi

{
  echo "============================================================"
  echo "[$(date -Iseconds)] Starting Autopilot mode=${MODE}"
  "${VENV_PYTHON}" "${PROJECT_DIR}/autopilot_cli.py" \
    --mode "${MODE}"
  echo "[$(date -Iseconds)] Finished Autopilot mode=${MODE}"
} >> "${LOG_FILE}" 2>&1
