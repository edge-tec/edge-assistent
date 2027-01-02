# Real Production Test Results & Evidence

## Automated Test Suite
- **25-Scenario E2E Suite (`tests/test_video_production_25.py`):** 6/6 test groups (25/25 scenarios) **PASSED**
- **Hybrid Voice/Subtitle/Video Engine Suite (`tests/test_hybrid_voice_video_engine.py`):** 8/8 **PASSED**
- **Full Repository Regression Suite (`unittest discover -s tests`):** 312/312 **PASSED (`OK`)**
- **Streamlit UI Execution (`AppTest` on `ui/voice_subtitle_studio.py`):** 7 tabs, 25 buttons, 13 selectboxes, **0 exceptions**

## Real Generated Media Artifacts & Measurements
1. **Live Mastered Bangladeshi Bengali Neural Audio (`edge_tts` · `bn-BD-NabanitaNeural`):**
   - File: `output/verification_samples/voice_samples/sample_bn_bd_neural.wav` (683,214 bytes)
   - FFprobe/FFmpeg QA: **100/100**, `duration = 7.116s`, `48000 Hz`, `pcm_s16le`, `integrated_lufs = -15.0 LUFS`, `true_peak = -1.0 dBFS`, `silence_ratio = 16.6%`, `wpm = 143.3`, `critical_errors = []`.
2. **Live Mastered English Neural Audio (`edge_tts` · `en-US-AndrewNeural`):**
   - File: `output/verification_samples/voice_samples/sample_en_us_neural.wav` (667,086 bytes)
   - FFprobe/FFmpeg QA: **100/100**, `duration = 6.948s`, `48000 Hz`, `pcm_s16le`, `integrated_lufs = -14.5 LUFS`, `true_peak = -1.0 dBFS`, `silence_ratio = 9.5%`, `wpm = 112.3`, `critical_errors = []`.
3. **Real HyperFrames CLI Lint & Render (`hyperframes v0.10.63`):**
   - `hyperframes lint`: `ok = true`, `errorCount = 0`, `warningCount = 0`, `filesScanned = 3`.
   - `hyperframes render --quality draft`: `output/verification_samples/hf_cli_test/hyperframes_rendered.mp4` (`506,082` bytes, `1920x1080`, `h264`, `4.000000s`, 120/120 frames, hardware GPU in `4.3s`).
4. **Real 30-Second Bengali Short Video (`1080×1920`):**
   - File: `output/verification_samples/videos/channels/EdgeTechBD/Technology/2027/01/verify_30s_bn_short/final/final_video.mp4` (`2,506,582` bytes)
   - FFprobe QA: **100/100**, `1080x1920`, `30.0 fps`, `h264/aac/yuv420p/48000 Hz`, `duration = 30.0s` (delta `0.0s`), `av_sync_delta = 0.0s`, `black_frames = 0`.
   - Subtitle QA: **99/100**, `bn`, `wer = 0.0`, zero `000000` artifacts, zero Unicode errors.
5. **Real 65-Second 3D Animated Long-Form Video (`1280×720` — proves 30s Reel cap removed):**
   - File: `output/verification_samples/videos/channels/EdgeTechBD/Technology/2027/01/verify_65s_3d_long/final/final_video.mp4` (`1,829,931` bytes)
   - FFprobe QA: **100/100**, `1280x720`, `30.0 fps`, `duration = 65.0s` (delta `0.0s`), `av_sync_delta = 0.0s`, `black_frames = 0`.
   - 3D Assets: `animation_3d/character_rig.json`, `animation_3d/blender_scene.py`, `animation_3d/scene_01_3d.html..scene_03_3d.html` (`is_slideshow = false`).
6. **Backend Facebook Manual Approval Security Test:**
   - Unapproved `PlatformPublisher.upload_facebook()` → **BLOCKED** (`FacebookApprovalRequiredError`), queued in `fb_video_approvals` (`PENDING_APPROVAL`), zero HTTP requests sent.
   - Tampered video after approval → **BLOCKED** (SHA-256 mismatch).
   - Explicitly approved exact file + Page ID → **ALLOWED** and marked `PUBLISHED`.
