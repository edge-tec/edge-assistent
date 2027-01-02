# Task Hub recovery and Studio drafts

Local implementation report, 2 January 2027. Base commit `4cf061d`. No production rollout or remote publication was performed.

## Audit and changes

| Area | Finding and implementation |
| --- | --- |
| Task ownership | The 120-second claim could expire mid-render. In `modules/task_engine.py` the pool renews every 20 seconds. Each claim increments a generation. Worker state and checkpoint writes check the generation, expiry, owner and stop flag in a write transaction. A worker that lost ownership cannot mark a task complete. |
| Recovery | The previous 25-row scan could indefinitely hide runnable work behind blocked jobs. Claims now scan beyond those rows and pause children with missing or cancelled prerequisites. Active claims cannot be manually retried. Completed and cancelled records remain terminal. |
| Workflow | `api/task_api.py` adds authenticated POST `/tasks/workflows` using the existing server middleware. A transaction commits up to 100 named tasks in dependency order. A repeated request key returns the same IDs for the same payload and rejects a changed payload. Blank instructions, cycles and unknown dependencies fail before commit. |
| Studio | The previous Task Hub handler produced title cards and silent audio. The synthetic harness lives in `tests/render_fixture.py` and is used only by `tests/test_autonomous_fault_injection.py`. The production adapter in `modules/render_recovery.py` calls Studio and checks decoded video, volume, timing, structural QA and footage. A missing FFprobe cannot pass a media check. |
| Media | `modules/youtube_studio_engine.py` persists project identity, validated structured responses, scene media and narration, and normalized 1080p25 scene segments. A changed source, timing or checksum triggers re-encoding. The final pass composites transitions, overlays and audio, then replaces the MP4 after stream and duration checks. The final composite restarts after interruption. `modules/video_providers.py` and Studio use short filenames in the output directory for eSpeak. The free photo fallback now calls the existing client with its actual argument types. |
| Provider routing | `modules/provider_failover.py` respects configured AI_PROVIDER_PRIORITY, request caps, provider cooldowns and estimated per-provider spending gates. JSON requests require schema validation. Empty or invalid answers can fall through to another configured provider. New provider health errors store categories without raw vendor responses. Provider eligibility is rechecked periodically. |
| Workers | `worker.py` retains separate research, AI, rendering, publishing and general queues. Task Hub defaults to one render slot. EDGE_RENDER_WORKERS accepts 1 through 4. Check RAM and disk before increasing it. Missing handlers pause. Facebook jobs require the original Page and live mode at acceptance and execution. `modules/operations.py` extends transient recovery for legacy media jobs. Ambiguous publication remains subject to reconciliation. |
| Visibility | `ui/task_dashboard.py` reports workers seen within 75 seconds, current claims, recovery counts, due times and stages. Totals cover all task rows. Video downloads load on demand. The Task Hub stop control covers its own pool. Separate pollers and legacy services have separate controls. |
| Deployment | Dockerfile installs eSpeak NG. docker-compose.yml persists /app/videos. .dockerignore excludes local videos and task state exports. |

## Execution and storage

The first engine initialization adds `autonomous_tasks.generation` with default zero, the `task_ready` index and the `task_workflows` table. No existing columns are removed. SQLite WAL and the process lock retain the single-host deployment. The private JSON export is a recent-task snapshot. Use SQLite backup and a matching copy of the video directory for restoration.

Queued work progresses through Running and handler stages to Completed. Retryable failures use Retrying or Recovering with backoff. A provider outage waits for provider eligibility. Local capacity checks gate resource waits. Owner review pauses unverified work. Stop and pause are cooperative, so a running subprocess can finish its current operation. An unresponsive live thread can still renew a lease. Recovery from a process crash occurs after lease expiry and a supervisor sweep.

Example workflow payload for the authenticated API

```json
{
  "request_key": "river-brief-v1",
  "nodes": {
    "research": {"task_type": "research", "instructions": "River conservation"},
    "outline": {"task_type": "ai_generation", "instructions": "Outline an explainer on river conservation", "dependencies": ["research"]}
  }
}
```

Dependencies enforce order. They do not automatically pass research text into another prompt. Task Hub video work produces drafts. A pending request with publish_youtube set pauses after draft validation. Authorized Studio channel plans retain responsibility for delivery, rights checks and upload reconciliation. Inspect uncertain remote outcomes before any retry.

## Validation

All 272 unittest cases passed in 32.127 seconds. Compose configuration validation and git diff whitespace checks passed. The local suite runs against an isolated checkout without the owner's .env. The new tests in `tests/test_durable_execution.py` include generation fencing, dependency starvation, stale worker filtering, atomic graph rollback, missing deliverables, lease renewal, a process exit after three of four actual FFmpeg segments and repair of a damaged segment. The Studio integration uses simulated research, script providers, a credit failure and test images with real eSpeak NG, FFmpeg, FFprobe and decoded media checks. No live quota was consumed for this test. Existing publisher and webhook tests exercise controlled failures and deduplication with test doubles.

A separate local microbenchmark persisted 100 of 100 jobs after reopening SQLite. Median enqueue time was 0.90 ms and p95 was 1.08 ms. Three expired claims were recovered and completed. Three threads completed the 100 trivial handlers in approximately 0.35 seconds including polling. This measures queue overhead only. No live uptime, production recovery rate, billing accuracy or upload throughput was measured.

## Release and rollback

1. Preserve current SQLite databases using SQLite backup, existing secrets, output and videos. Protect the backup directory. For a container upgrade, copy any videos from the old container before mounting the new host directory.
2. In staging, use the development branch with the existing environment. Check FFmpeg, FFprobe, eSpeak NG, writable storage, API credentials, owner limits and local dry-run settings. Run `python -m unittest discover -s tests -t .` in an isolated checkout. Check `docker compose config --quiet`.
3. Start one worker per database via the existing supervisor. For a Compose installation use `docker compose up -d --build` after staging checks. Verify fresh heartbeats, a draft with real authorized inputs, restart recovery, and a controlled channel delivery before enabling unattended delivery.
4. To roll back, stop the new worker, preserve all current data, and return to the prior application image. Keep the additive schema. Reconcile new waiting states and pending Studio tasks before restarting an older worker because the old handler can produce synthetic output. If a database restore is necessary, restore a verified snapshot to a separate location and reconcile newer jobs and remote delivery receipts before switching.

## Remaining scope

No live YouTube, Facebook, paid-provider, server restart or multi-host test was performed. Fixed queue handlers and explicit dependency graphs cover part of the requested architecture. Open-ended autonomous replanning, twenty separately permissioned agents, global cost reservation, distributed high availability, predictive monitoring and full disaster recovery drills remain outstanding. API costs are estimates. Rights and editorial accuracy still require evidence. Legacy queues and scheduled automation remain separate, with existing retry limits for unclassified errors. A valid draft does not imply publication.
