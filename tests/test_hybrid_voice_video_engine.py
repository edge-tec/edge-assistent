"""End-to-End Production Tests for the Human-Like AI Voice Engine, Whisper Dual-Language Subtitle Engine & HyperFrames + FFmpeg Hybrid Video Engine."""

from __future__ import annotations

import json
import math
import struct
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

from config.settings import Settings
from modules.hybrid_video_engine import (
    HYBRID_PROJECT_DIRS,
    RENDER_PROFILES,
    FFprobeQualityVerifier,
    HybridVideoEngine,
    HyperFramesComposer,
    detect_ffmpeg_encoders,
    detect_hyperframes_cli,
    mix_master_audio,
)
from modules.subtitle_engine import (
    WhisperSubtitleEngine,
    normalize_bengali_subtitle,
    validate_bengali_unicode,
)
from modules.voice_engine import (
    AIVoiceDirector,
    HumanVoiceEngine,
    PronunciationDictionary,
    ScriptSpeechOptimizer,
    VoiceQualityInspector,
    VoiceStageBlockedError,
    concat_scene_wavs,
    int_to_bangla_words,
    master_voice_audio,
)


def _write_test_speech_wav(path: Path, duration_sec: float = 2.4, sample_rate: int = 48000, freq: float = 220.0, amp: float = 0.25) -> Path:
    """Create a real clean multi-harmonic non-silent WAV file for acoustic mastering & FFmpeg tests."""
    path.parent.mkdir(parents=True, exist_ok=True)
    n_frames = int(duration_sec * sample_rate)
    frames = bytearray()
    for i in range(n_frames):
        t = i / sample_rate
        # Modulate amplitude slightly like spoken syllables so silencedetect/RMS behave realistically
        env = 0.65 + 0.35 * math.sin(2.0 * math.pi * 2.5 * t)
        val = env * amp * (
            0.6 * math.sin(2.0 * math.pi * freq * t)
            + 0.3 * math.sin(2.0 * math.pi * (freq * 2.0) * t)
            + 0.1 * math.sin(2.0 * math.pi * (freq * 3.0) * t)
        )
        sample = max(-32767, min(32767, int(val * 32767)))
        frames.extend(struct.pack("<h", sample))
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(bytes(frames))
    return path


class TestHybridVoiceSubtitleVideoEngine(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.settings = Settings(
            db_path=self.root / "db" / "test.db",
            output_dir=self.root / "output",
            log_file=self.root / "logs" / "test.log",
            groq_api_key="",
            openai_api_key="",
            gemini_api_key="",
            gemini_api_keys="",
            elevenlabs_api_key="",
            azure_speech_key="",
            google_cloud_tts_key="",
            cartesia_api_key="",
            ffmpeg_hwaccel="cpu",
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_01_bangla_number_currency_and_pronunciation_optimizer(self) -> None:
        self.assertEqual(int_to_bangla_words(2027), "দুই হাজার সাতাশ")
        self.assertEqual(int_to_bangla_words(150000), "এক লক্ষ পঞ্চাশ হাজার")

        pd_path = self.root / "pronunciation_dictionary.json"
        pdict = PronunciationDictionary(pd_path)
        pdict.set_entry("Hostvra", "হোস্টভ্রা", locale="bn-BD")
        reloaded = PronunciationDictionary(pd_path)
        self.assertEqual(reloaded.get_all("bn-BD").get("Hostvra"), "হোস্টভ্রা")

        opt = ScriptSpeechOptimizer(reloaded)
        bn_res = opt.optimize("২০২৭ সালে Hostvra ও AI প্ল্যাটফর্মে ৳15000 এবং 95% প্রবৃদ্ধি হয়েছে।", locale="bn-BD")
        self.assertIn("দুই হাজার সাতাশ", bn_res["spoken"])
        self.assertIn("হোস্টভ্রা", bn_res["spoken"])
        self.assertIn("এ আই", bn_res["spoken"])
        self.assertIn("পনেরো হাজার টাকা", bn_res["spoken"])
        self.assertIn("পঁচানব্বই শতাংশ", bn_res["spoken"])
        # Original script preserved intact
        self.assertIn("৳15000", bn_res["original"])

        en_res = opt.optimize("In 2027, FFmpeg and $500 budgets achieve 99% quality.", locale="en-US")
        self.assertIn("five hundred dollars", en_res["spoken"])
        self.assertIn("F F mpeg", en_res["spoken"])

    def test_02_ai_voice_director_scene_modulation(self) -> None:
        director = AIVoiceDirector()
        hook = director.direct_scene("scene_01", "আপনি কি জানেন ২০২৭ সালে কী বদলে যাচ্ছে?", section="Hook", style="documentary", scene_index=0, total_scenes=3, locale="bn-BD")
        body = director.direct_scene("scene_02", "রহস্য উন্মোচন করতে চলুন গভীরে যাই?", section="Body", style="documentary", scene_index=1, total_scenes=3, locale="bn-BD")
        cta = director.direct_scene("scene_03", "চ্যানেলটি সাবস্ক্রাইব করে সাথেই থাকুন।", section="CTA", style="documentary", scene_index=2, total_scenes=3, locale="bn-BD")
        self.assertGreater(hook.speaking_speed, cta.speaking_speed)
        self.assertIn("hook", hook.emotion)
        self.assertEqual(body.emotion, "curious_suspenseful")
        self.assertEqual(cta.emotion, "warm_reflective_closing")

    def test_03_robotic_fallback_blocked_when_no_provider_available(self) -> None:
        eng = HumanVoiceEngine(self.settings)
        # In local_offline mode with no local kokoro/piper/coqui configured, must BLOCK cleanly (no robotic fallback!)
        with self.assertRaises(VoiceStageBlockedError):
            eng.synthesize_segment(
                "Testing voice block without offline engine.",
                self.root / "blocked_out",
                locale="en-US",
                mode="local_offline",
            )

    def test_04_real_audio_mastering_and_measurable_voice_qa(self) -> None:
        raw_wav = _write_test_speech_wav(self.root / "raw_scene1.wav", duration_sec=2.0, amp=0.18)
        mastered_1 = self.root / "scene1_master.wav"
        m_info = master_voice_audio(raw_wav, mastered_1, target_lufs=-14.0, true_peak_db=-1.0, sample_rate=48000)
        self.assertTrue(m_info["ok"])
        self.assertTrue(mastered_1.is_file())

        inspector = VoiceQualityInspector(target_score=95, min_pass_score=80)
        qa_good = inspector.inspect_audio(
            mastered_1,
            expected_text="নদীর দুই পাশে সবুজ গাছ",
            provider="azure_tts",
            locale="bn-BD",
            transcript_text="নদীর দুই পাশে সবুজ গাছ",
        )
        self.assertTrue(qa_good["passed"], f"Expected mastered WAV to pass QA: {qa_good}")
        self.assertGreaterEqual(qa_good["score"], 90)
        self.assertEqual(qa_good["metrics"]["sample_rate_hz"], 48000)
        self.assertEqual(qa_good["metrics"]["whisper_wer"], 0.0)

        # Unverified / robotic provider must be rejected with critical error
        qa_robotic = inspector.inspect_audio(mastered_1, expected_text="hello", provider="espeak_robotic", locale="en-US")
        self.assertFalse(qa_robotic["passed"])
        self.assertTrue(any("unverified_or_robotic_provider" in e for e in qa_robotic["critical_errors"]))

        # Silent audio must fail with critical error
        silent_wav = _write_test_speech_wav(self.root / "silent.wav", duration_sec=1.5, amp=0.0001)
        qa_silent = inspector.inspect_audio(silent_wav, expected_text="hello", provider="edge_tts", locale="en-US")
        self.assertFalse(qa_silent["passed"])
        self.assertIn("inaudible_or_silent_audio", qa_silent["critical_errors"])

        # Concatenation & timeline calculation
        raw2 = _write_test_speech_wav(self.root / "raw_scene2.wav", duration_sec=1.8, amp=0.22)
        mastered_2 = self.root / "scene2_master.wav"
        master_voice_audio(raw2, mastered_2)
        merged = concat_scene_wavs([mastered_1, mastered_2], self.root / "master_vo.wav")
        self.assertEqual(len(merged["scene_timeline"]), 2)
        self.assertGreater(merged["total_duration_sec"], 3.0)

    def test_05_whisper_dual_language_subtitles_and_bengali_validation(self) -> None:
        self.assertEqual(normalize_bengali_subtitle("বাংলাদেশ   বাংলাদেশ বাংলাদেশ সুন্দর।"), "বাংলাদেশ সুন্দর।")
        self.assertTrue(validate_bengali_unicode("াভুল চিহ্ন"))
        self.assertEqual(validate_bengali_unicode("বাংলাদেশ একটি সুন্দর দেশ।"), [])

        vo_wav = _write_test_speech_wav(self.root / "vo_sub.wav", duration_sec=4.0, amp=0.22)
        pdir = self.root / "sub_proj"
        sub_eng = WhisperSubtitleEngine(self.settings)
        res = sub_eng.generate_dual_subtitles(
            vo_wav,
            pdir,
            reference_script="২০২৭ সালে বাংলাদেশ প্রযুক্তি খাতে এগিয়ে যাচ্ছে। আধুনিক এআই স্টুডিও এখন সবার হাতে।",
            primary_language="bn",
            aspect="16:9",
            secondary_translation_lines=[
                "In 2027 Bangladesh is advancing rapidly in technology.",
                "Modern AI studios are now accessible to everyone.",
            ],
        )
        self.assertTrue(res["ok"], f"Subtitle QA failed: {res['report']}")
        for key in ("bn_srt", "en_srt", "bn_vtt", "en_vtt", "bn_ass", "en_ass", "word_timestamps", "quality_report"):
            fp = Path(res["files"][key])
            self.assertTrue(fp.is_file() and fp.stat().st_size > 20, f"Missing subtitle artifact: {key}")
        self.assertIn("WEBVTT", Path(res["files"]["bn_vtt"]).read_text(encoding="utf-8"))
        self.assertIn("In 2027 Bangladesh", Path(res["files"]["en_srt"]).read_text(encoding="utf-8"))

        # Partial cue update regenerates SRT/VTT/ASS cleanly
        upd = sub_eng.update_subtitle_cue(pdir, language="en", cue_index=1, new_text="In 2027 Bangladesh leads digital innovation.")
        self.assertTrue(upd["ok"])
        self.assertIn("leads digital innovation", Path(res["files"]["en_srt"]).read_text(encoding="utf-8"))

        # Verify LLM subtitle translation calls ProviderFailoverManager.configured_providers + execute_with_failover cleanly
        with patch("modules.provider_failover.ProviderFailoverManager.configured_providers", return_value=[object()]), \
             patch("modules.provider_failover.ProviderFailoverManager.execute_with_failover", return_value={"ok": True, "text": '["Translated line one."]'}) as mock_exec:
            translated = sub_eng._translate_via_llm(["একটি পরীক্ষামূলক লাইন।"], source_lang="bn", target_lang="en")
            self.assertEqual(translated, ["Translated line one."])
            mock_exec.assert_called_once()

    def test_06_hyperframes_composition_and_hybrid_multi_profile_render_with_partial_rerender(self) -> None:
        self.assertGreaterEqual(len(RENDER_PROFILES), 11)
        enc_info = detect_ffmpeg_encoders("cpu")
        self.assertTrue(enc_info["has_libx264"])
        hf_cli = detect_hyperframes_cli()
        self.assertIn("installed", hf_cli)

        # Prepare real mastered voiceover + BGM wav for end-to-end FFmpeg + HyperFrames render
        vo_wav = _write_test_speech_wav(self.root / "end2end_vo.wav", duration_sec=3.0, freq=240.0, amp=0.22)
        bgm_wav = _write_test_speech_wav(self.root / "end2end_bgm.wav", duration_sec=4.0, freq=140.0, amp=0.12)

        eng = HybridVideoEngine(self.settings, base_root=self.root)
        scenes = [
            {
                "scene_id": "scene_01",
                "section": "Hook",
                "heading": "Chapter One",
                "on_screen_text": "Hybrid Video Studio Engine",
                "narration": "২০২৭ সালে হাইপারফ্রেমস এবং এফএফএমপেগ একসাথে ভিডিও তৈরি করছে।",
                "motion_graphics": "title_card",
            },
            {
                "scene_id": "scene_02",
                "section": "Data",
                "heading": "Studio Metrics",
                "on_screen_text": "98% Broadcast Mastering",
                "narration": "অটোমেটিক বাংলা ও ইংরেজি সাবটাইটেল এখন পুরোপুরি নিখুঁত।",
                "motion_graphics": "stat_chart",
                "stat_value": "98%",
            },
        ]

        summary = eng.produce_hybrid_video(
            channel_name="TechBangla",
            project_id="ep_001",
            title="Hybrid Studio Demo",
            scenes=scenes,
            locale="bn-BD",
            style="documentary",
            profiles=["720p_preview", "youtube_shorts"],
            bgm_path=bgm_wav,
            burn_subtitles=True,
            existing_voice_wav=vo_wav,
        )
        self.assertTrue(summary["ok"], f"Hybrid production QA failed: {summary}")
        pdir = Path(summary["project_dir"])

        # Verify exact permanent directory structure under videos/channels/<channel>/<project_id>/
        self.assertTrue((pdir / "publishing.json").is_file())
        for rel in HYBRID_PROJECT_DIRS:
            self.assertTrue((pdir / rel).is_dir(), f"Missing permanent subdir: {rel}")

        # Verify HyperFrames composition artifacts
        self.assertTrue((pdir / "hyperframes" / "index.html").is_file())
        self.assertTrue((pdir / "hyperframes" / "compositions" / "scene_01.html").is_file())
        self.assertTrue((pdir / "hyperframes" / "compositions" / "scene_02.html").is_file())
        self.assertTrue((pdir / "hyperframes" / "project_manifest.json").is_file())
        self.assertIn("window.__timelines", (pdir / "hyperframes" / "compositions" / "scene_01.html").read_text(encoding="utf-8"))

        # Verify BGM sidechain ducking mastered audio
        self.assertTrue(summary["audio_mix"]["bgm_ducked"])
        self.assertTrue((pdir / "audio" / "master_audio.wav").is_file())

        # Verify BOTH 16:9 (1280x720) and 9:16 Shorts (1080x1920) passed real FFprobe QA
        r_prev = summary["renders"]["720p_preview"]
        r_short = summary["renders"]["youtube_shorts"]
        self.assertTrue(r_prev["qa"]["passed"], f"720p_preview QA failed: {r_prev['qa']}")
        self.assertEqual(r_prev["qa"]["resolution"], "1280x720")
        self.assertTrue(r_short["qa"]["passed"], f"youtube_shorts QA failed: {r_short['qa']}")
        self.assertEqual(r_short["qa"]["resolution"], "1080x1920")
        self.assertTrue((pdir / "reports" / "ffprobe_report.json").is_file())
        self.assertTrue((pdir / "reports" / "render_quality.json").is_file())
        self.assertTrue((pdir / "reports" / "voice_quality_report.json").is_file())
        self.assertTrue((pdir / "reports" / "subtitle_quality_report.json").is_file())

        # Partial re-rendering: modify ONLY scene_02 and verify scene_01 checkpoint is reused!
        partial = eng.re_render_single_scene(
            project_dir=pdir,
            scene_id="scene_02",
            updated_scene={"on_screen_text": "Updated Scene 2 Metric 99%"},
            profile_id="720p_preview",
        )
        self.assertTrue(partial["ok"], f"Partial re-render failed: {partial}")
        self.assertEqual(partial["reused_segments"], 1)
        self.assertEqual(partial["total_segments"], 2)

    def test_07_rest_api_routes_registered_on_unified_server(self) -> None:
        from api.server import app

        paths = {getattr(r, "path", "") for r in app.routes}
        for expected in (
            "/studio/voice/audit",
            "/studio/voice/providers",
            "/studio/voice/preview",
            "/studio/voice/dictionary",
            "/studio/subtitles/backends",
            "/studio/subtitles/update_cue",
            "/studio/hybrid/capabilities",
            "/studio/hybrid/produce",
            "/studio/hybrid/rerender_scene",
            "/studio/hybrid/projects",
        ):
            self.assertIn(expected, paths, f"Missing FastAPI route: {expected}")

    def test_08_voice_tools_resilience_and_proactive_activity_cleanup(self) -> None:
        from database.db import VideoBrainDB
        from modules.operations import Ops
        from modules.proactive_engine import ProactiveEngine
        from modules.voice_tools import VoiceToolRegistry

        cfg = Settings(
            db_path=self.root / "db" / "alerts_test.db",
            output_dir=self.root / "output",
            log_file=self.root / "logs" / "alerts_test.log",
            dry_run=False,
            youtube_channel_id="",
            fb_page_access_token="fake_token",
            fb_page_id="1177418302116197",
        )
        db = VideoBrainDB(cfg.db_path)
        vt = VoiceToolRegistry(cfg, db)

        # 1) run_autonomous_youtube_studio_project must never raise ValueError on invalid mode or missing YouTube OAuth
        res_yt = vt.run_autonomous_youtube_studio_project(
            topic="Bangladesh AI Future",
            channel_name="",
            language="",
            publishing_mode="fully_autonomous",
        )
        self.assertTrue(res_yt["ok"])
        self.assertEqual(res_yt["publishing_mode"], "approval_required")
        self.assertEqual(res_yt["channel_name"], "Main Channel")

        # 2) reply_to_facebook_comment skips own-page comments & handles blank reply_text gracefully
        with patch.object(
            vt,
            "read_facebook_post_comments",
            return_value={
                "ok": True,
                "comments": [{"comment_id": "1177418302116197_999999", "is_own_page": True, "message": "Page own reply"}],
            },
        ):
            res_fb = vt.reply_to_facebook_comment("latest", "")
            self.assertTrue(res_fb["ok"])
            self.assertEqual(res_fb["status"], "skipped")

        # 3) ProactiveEngine must NOT turn synchronous 'activity' logs into failed background job cards
        #    and MUST auto-acknowledge stale old 'activity:' job_watchdog alerts
        ops = Ops(cfg)
        ops.activity("reply_to_facebook_comment", "failed", error="Tool error")
        pe = ProactiveEngine(cfg)
        stale = pe.create_alert(
            alert_key="job:8:failed",
            alert_type="job_watchdog",
            severity="warning",
            title="⚠️ ব্যাকগ্রাউন্ড জব #8 (failed)",
            message="activity: reply_to_facebook_comment — Tool error",
            notify_telegram=False,
        )
        self.assertIsNotNone(stale)
        pe.run_cycle()
        active_watchdogs = [a for a in pe.list_alerts(include_acknowledged=False) if a["alert_type"] == "job_watchdog"]
        self.assertEqual(active_watchdogs, [])


if __name__ == "__main__":
    unittest.main()
