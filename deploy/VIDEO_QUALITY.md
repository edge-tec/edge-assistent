# Automatic video and audio checks

Local verification on 2 January 2027, following recovery commit `f83e352`.

## Production behavior

- Online Studio renders and the standard video pipeline default to stock video. Set FOOTAGE_ONLY=true explicitly on installations that previously opted out. Existing saved jobs can carry their own options. Offline previews and explicitly selected photo mode remain available. Studio channel plans that publish still require approved media URLs.
- Pixabay and Pexels results are ranked using keyword overlap, framing, resolution and duration. Known synthetic labels, missing attribution links, repeated footage, unreadable files, insufficient resolution, little sampled motion and poorly exposed frames are filtered. This is a technical and metadata screen. It cannot prove authenticity, factual relevance or legal clearance. A slow scene may be rejected. Short stock clips may loop.
- Studio verifies per-scene cached files and reserves accepted clips when recovering missing scenes. A missing clip waits for another attempt. If all sources remain unavailable or approved URLs are insufficient, review the listed scenes and channel permissions.
- Bengali narration uses neural speech with word timings. Neural service errors no longer silently substitute a robotic speaker in the main generation paths. Explicit local voice selection is still possible. An offline preview can contain silent audio and should never be published.
- Each new narration clip is checked for missing data, silence, sustained clipping and long gaps. Active speech levels are matched without trimming sample timestamps. Bad audio is retried before it is cached. The Studio mix uses a 65 Hz high-pass filter, lower background level, ducking when applicable, and a target of −16 LUFS with −2 dBTP headroom. Listening and pronunciation checks are still necessary.
- Restart.command checks for active Task Hub leases as well as legacy work before attempting a restart. No in-progress jobs were deliberately stopped on the owner's installation.

## Local validation

All 277 unittest cases passed in 34.590 seconds on an isolated checkout. The five new production-quality tests cover bad audio, matched speech levels, retry of a failed narration scene, approved stock selection with reuse and corruption recovery, and real FFmpeg rejection of low-resolution, static and damaged test video. Provider responses in those tests are controlled fixtures.

A separate three-scene smoke test used Bengali eSpeak NG narration and local FFmpeg test patterns. The 1920 × 1080 output was 9.39 seconds for 9.386 seconds of narration. FFmpeg measured −17.06 LUFS integrated and −1.98 dBTP. The media inspector reported no blockers. These measurements do not describe the quality of a live neural narrator.

An isolated worker started twice and emitted fresh heartbeats from eight workers across five queues both times. The running desktop database had a legacy heartbeat and no autonomous_tasks table at inspection. The test environment could not reach the desktop health endpoints. The configured Pixabay request encountered a connection error and Edge TTS returned a DNS error. The live stack was not restarted. The existing dry-run setting was preserved. No upload was performed.

## Activation and rollback

On the desktop, wait for running jobs to finish and open Restart.command in Finder. Keep the launcher window open. Verify Task Hub heartbeats, both provider connections, an actual draft using the intended voice and representative footage, and channel approvals before enabling publication. Check system DNS and outbound HTTPS if provider failures persist outside the test environment. No API keys belong in logs or reports.

The release bundle contains both development commits after 4cf061d. Use the earlier recovery commit f83e352 for a code rollback after stopping workers and backing up data. This quality update adds no database columns. Versioned cache inputs may cause older media to be checked or rebuilt.
