#!/usr/bin/env bash
set -euo pipefail

# ==============================================================================
# Edge Assistant Pro — 1-Click In-House Zero-Rate-Limit AI Installer (Ollama)
# Installs Ollama locally on Ubuntu/Hostvra and pulls Qwen 2.5 (Bangla + Tools)
# ==============================================================================

MODEL="${1:-qwen2.5:7b}"

echo "=== [1/3] Installing Ollama In-House AI Engine ==="
if ! command -v ollama >/dev/null 2>&1; then
  curl -fsSL https://ollama.com/install.sh | sh
else
  echo "Ollama already installed: $(ollama --version)"
fi

echo "=== [2/3] Ensuring Ollama systemd service is active on 127.0.0.1:11434 ==="
systemctl enable --now ollama || true
sleep 2

echo "=== [3/3] Pulling In-House Bangla + Tool-Calling Model: ${MODEL} ==="
echo "(Note: For low-RAM VPS < 8GB, run: bash deploy/install_inhouse_ai.sh qwen2.5:3b)"
ollama pull "${MODEL}"

echo ""
echo "=== DONE! In-House Zero-Rate-Limit AI Ready ==="
echo "Endpoint: http://127.0.0.1:11434/v1"
echo "Model:    ${MODEL}"
echo "Enable 'In-House Local AI (Ollama)' in Edge Assistant Settings -> Section 1B and click Save."
