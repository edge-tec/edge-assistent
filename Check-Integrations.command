#!/bin/zsh
# Run the current source independently of any older dashboard process.
set -eu
cd "${0:A:h}"
umask 077
exec .venv/bin/python - <<'PY'
from config.settings import live_settings
from modules.integration_health import IntegrationHealthEngine
from modules.ai_failover import configured_failover_providers

cfg = live_settings()
engine = IntegrationHealthEngine(cfg)
print("Checking configured services. Small AI requests may use quota. No messages or posts.", flush=True)
summary = engine.test_all_apis()
for item in summary["services"]:
    print(f'{item["service"]:18} {item["status"]:18} {item["detail"]}')
print(f'Connected {summary["connected"]}/{summary["total"]} | Missing {summary["missing"]}')
if not configured_failover_providers(cfg):
    print("No backup AI configured. Run Setup-Local-AI.command or configure a provider.")
for item in engine.get_quota_and_error_report()["recent_failures"][:3]:
    print("Recent AI failure:", item["model"], item["reason"])
PY
