#!/usr/bin/env bash
# Daily automated video generation wrapper for Ubuntu Linux VPS cron jobs.
# Uses flock to prevent overlapping runs and logs all output with timestamps.

set -euo pipefail

PROJECT_DIR="${PROJECT_DIR:-/opt/ai-video-pipeline}"
VENV_PYTHON="${PROJECT_DIR}/.venv/bin/python"
LOG_DIR="${PROJECT_DIR}/logs"
LOCK_FILE="/tmp/ai_video_pipeline.lock"

mkdir -p "${LOG_DIR}"
LOG_FILE="${LOG_DIR}/pipeline_$(date +%Y-%m-%d).log"

cd "${PROJECT_DIR}"

# src.config reads .env as data through python-dotenv.
exec 200>"${LOCK_FILE}"
if ! flock -n 200; then
  echo "[$(date -Iseconds)] Another pipeline run is already active; exiting." >> "${LOG_FILE}"
  exit 0
fi

{
  echo "============================================================"
  echo "[$(date -Iseconds)] Starting scheduled AI video pipeline run"
  "${VENV_PYTHON}" "${PROJECT_DIR}/cli.py" \
    --topics-file "${PROJECT_DIR}/topics.txt"
  echo "[$(date -Iseconds)] Finished scheduled run"
} >> "${LOG_FILE}" 2>&1
