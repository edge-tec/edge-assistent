# System Audit Report — Edge Assistant Autonomous Video Production Platform

**Audit Date:** 2027-01-02  
**Workspace:** `/Volumes/EDGE/auto pilot app`  
**Backup Branch:** `backup/pre-phase-audit-20270102` (created at commit `d5ffaee`)  
**Database Backup:** `database/video_brain.db.pre_audit_backup` (712 KB, SQLite `PRAGMA integrity_check` = `ok`, 80 tables)

## 1. Architecture Inventory
- **Frontend Framework:** Streamlit (`1.69+`) multipage dashboard (`ui/dashboard.py`, `ui/voice_subtitle_studio.py`, `ui/task_dashboard.py`, `ui/voice_tab.py`, `ui/youtube_connect_ui.py`) + PWA Live Voice web UI (`/live`).
- **Backend Framework:** FastAPI + Uvicorn (`api/server.py`, `api/voice_api.py`, `api/task_api.py`, `api/hybrid_studio_api.py`, `api/fb_webhook.py`, `api/security.py`) — 131 registered API routes, zero duplicate routes.
- **Database Architecture:** SQLite (`database/video_brain.db`) with persistent tables for tasks (`autonomous_tasks`, `task_checkpoints`, `task_logs`, `task_subtasks`), schedules (`persistent_schedules`, `channel_publish_schedules`), channel locks (`channel_niche_locks`, `channel_topic_history`), voice defaults (`voice_character_defaults`), Facebook video approvals (`fb_video_approvals`), provider failover health (`provider_health`), YouTube Studio projects (`yt_studio_projects`), and permanent file registry (`permanent_files`, `file_versions`).
- **Voice Generation Modules:** `modules/voice_engine.py` (`HumanVoiceEngine`, `ScriptSpeechOptimizer`, `PronunciationDictionary`, `AIVoiceDirector`, `VoiceQualityInspector`, 10 authorized neural providers), `modules/video_production_core.py` (14 Voice Character archetypes), `src/voiceover.py`, `modules/bangla_studio.py`.
- **Subtitle Generation Modules:** `modules/subtitle_engine.py` (`WhisperSubtitleEngine`: Groq Whisper, OpenAI Whisper, Faster-Whisper, Local Whisper CLI, forced alignment; Bengali Unicode NFC + placeholder sanitizer), `src/subtitles.py`.
- **Video Production & Rendering Modules:** `modules/hybrid_video_engine.py` (`HyperFramesComposer`, `FFprobeQualityVerifier`, 11 rendering profiles, hardware acceleration auto-detect + CPU `libx264` fallback), `modules/video_production_core.py` (`DurationPlan`, `ThreeDAnimationComposer`, `RealFootageValidator`, `PermanentVideosLibrary`), `modules/youtube_studio_engine.py`, `modules/media_engine.py`, `modules/render_recovery.py`.
- **Installed Local Media Toolchain:**
  - `ffmpeg`: `9.1` (`libx264`, `libass`, `libharfbuzz`, `h264_videotoolbox`, `loudnorm`, `sidechaincompress`)
  - `ffprobe`: `9.1`
  - `hyperframes`: `v0.10.63` (Chrome pre-cached at `~/.cache/hyperframes/chrome/`)
  - `whisper-cli`: `/opt/homebrew/bin/whisper-cli`, `edge-tts`: installed in `.venv`
- **Background Workers & Scheduler:** `worker.py` (exclusive DB lock, `Ops`, `ParallelTaskPool`, `PersistentTaskScheduler`, `ChannelPublishingScheduler`, `FacebookAutoPoller`, `ProactiveEngine`).
- **YouTube & Facebook Integrations:** `modules/publisher.py`, `modules/fb_approval_gateway.py`, `modules/fb_auto_poller.py`, `modules/youtube_oauth.py`.
- **Git & Deployment:** Remote `https://github.com/edge-tec/edge-assistent.git` (`main`), deployed on Hostvra Ubuntu 24.04 VPS (`/var/www/assistent.edgetec.org/public_html`, `edge-assistant.service`). Local SSH keys are not accessible inside sandbox; live VPS deployment uses the verified `git pull origin main && systemctl restart edge-assistant` workflow.
