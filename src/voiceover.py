"""AI voiceover synthesis using Gemini TTS (primary) or Edge TTS (zero-key fallback)."""

from __future__ import annotations

import asyncio
import base64
import concurrent.futures
import logging
import shutil
import subprocess
import time
import wave
from pathlib import Path

import edge_tts
from google import genai
from modules.meter import measured

logger = logging.getLogger(__name__)


class VoiceoverGenerator:
    """Generates per-scene narration audio using Gemini TTS or Edge TTS."""

    def __init__(
        self,
        gemini_api_key: str,
        provider: str = "gemini",
        gemini_tts_model: str = "gemini-3.8-flash-lite-tts",
        gemini_voice: str = "Kore",
        cloned_voice_id: str = "",
        edge_voice: str = "bn-BD-PradeepNeural",
        speed: float = 1.0,
    ) -> None:
        self._provider = provider.lower().strip()
        self._gemini_tts_model = gemini_tts_model
        self._gemini_voice = gemini_voice
        self._cloned_voice_id = cloned_voice_id.strip()
        self._edge_voice = edge_voice
        self._speed = max(0.75, min(1.5, float(speed)))
        self._gemini_rate_limited = False
        self._quota_key = gemini_api_key
        self._client = (
            genai.Client(
                api_key=gemini_api_key,
                http_options={"api_version": "v1beta", "retry_options": {"attempts": 1}, "timeout": 25_000},
            )
            if gemini_api_key
            else None
        )

    def synthesize(self, text: str, output_stem: Path) -> tuple[Path, float]:
        """
        Synthesize spoken narration to an audio file and return (audio_path, duration_seconds).

        Supports:
        - provider='cloned': uses saved Gemini replicated voice ID (gemini-3.8-flash-tts)
        - provider='gemini': uses Gemini prebuilt studio voice
        - provider='edge': uses free Edge neural voice

        Only preset voices fall back to Edge TTS. Keep the selected speaker for cloned audio.
        """
        cleaned_text = " ".join(text.strip().split())
        if not cleaned_text:
            raise ValueError("Cannot synthesize empty narration text.")

        output_stem.parent.mkdir(parents=True, exist_ok=True)

        use_gemini = self._provider in ("gemini", "cloned")
        if use_gemini and not self._gemini_rate_limited:
            wav_path = output_stem.with_suffix(".wav")
            try:
                self._synthesize_gemini_with_timeout(cleaned_text, wav_path, timeout_sec=30.0)
                if abs(self._speed - 1.0) >= 0.02:
                    _apply_audio_speed(wav_path, self._speed)
                duration = probe_audio_duration(wav_path)
                return wav_path, duration
            except Exception as exc:
                if self._provider == "cloned":
                    raise RuntimeError("ক্লোন করা কণ্ঠে অডিও তৈরি হয়নি। Gemini সংযোগ, কোটা ও ভয়েস প্রোফাইল যাচাই করুন।") from exc
                err_text = str(exc)
                if "429" in err_text or "Too Many Requests" in err_text or "RESOURCE_EXHAUSTED" in err_text:
                    self._gemini_rate_limited = True
                    logger.warning(
                        "Gemini TTS rate limit (429) reached. Switching remaining scenes to Edge TTS (%s).",
                        self._edge_voice,
                    )
                else:
                    logger.warning(
                        "Gemini TTS failed (%s). Falling back to Edge TTS (%s).",
                        exc,
                        self._edge_voice,
                    )

        mp3_path = output_stem.with_suffix(".mp3")
        self._synthesize_edge(cleaned_text, mp3_path)
        duration = probe_audio_duration(mp3_path)
        return mp3_path, duration

    def _synthesize_gemini_with_timeout(self, text: str, dest_wav: Path, timeout_sec: float = 30.0) -> None:
        """Guard Gemini TTS streaming against hanging connections on 429/network stalls."""
        pool = concurrent.futures.ThreadPoolExecutor(max_workers=1)
        future = pool.submit(self._synthesize_gemini, text, dest_wav)
        try:
            future.result(timeout=timeout_sec)
        except concurrent.futures.TimeoutError as exc:
            raise TimeoutError(f"Gemini TTS timed out after {timeout_sec:.0f}s") from exc
        finally:
            pool.shutdown(wait=False, cancel_futures=True)

    def _synthesize_gemini(self, text: str, dest_wav: Path, max_retries: int = 1) -> None:
        if not self._client:
            raise RuntimeError("Gemini client not initialized (missing GEMINI_API_KEY).")

        if self._provider == "cloned":
            if not self._cloned_voice_id:
                raise ValueError("Cloned voice selected, but no cloned_voice_id is configured.")
            active_voice = self._cloned_voice_id
            # Gemini Voice Replication uses gemini-3.8-flash-tts
            candidate_models = ["gemini-3.8-flash-tts"]
        else:
            active_voice = self._gemini_voice
            candidate_models = [self._gemini_tts_model]
            for fallback in ("gemini-3.8-flash-lite-tts", "gemini-3.8-flash-tts"):
                if fallback not in candidate_models:
                    candidate_models.append(fallback)

        last_err: Exception | None = None
        for tts_model in candidate_models:
            for attempt in range(1, max_retries + 1):
                try:
                    stream = measured(self._client.interactions.create, _key=self._quota_key,
                        model=tts_model,
                        input=[
                            {
                                "type": "user_input",
                                "content": [
                                    {
                                        "type": "text",
                                        "text": text,
                                        "annotations": [
                                            {
                                                "type": "speech_metadata",
                                                "style": "clear, engaging documentary narrator",
                                            }
                                        ],
                                    }
                                ],
                            }
                        ],
                        response_format={"type": "audio"},
                        generation_config={
                            "speech_config": [{"voice": active_voice}],
                        },
                        stream=True,
                    )
                    chunks: list[bytes] = []
                    for event in stream:
                        if getattr(event, "event_type", None) == "step.delta":
                            delta = getattr(event, "delta", None)
                            if delta and getattr(delta, "type", None) == "audio" and getattr(delta, "data", None):
                                chunks.append(base64.b64decode(delta.data))
                    pcm_bytes = b"".join(chunks)
                    if not pcm_bytes:
                        raise RuntimeError(f"Gemini TTS ({tts_model}) returned no audio data.")
                    self._write_pcm_wav(dest_wav, pcm_bytes, sample_rate=24000)
                    return
                except Exception as exc:
                    last_err = exc
                    err_str = str(exc)
                    logger.warning(
                        "Gemini TTS failed with %s (attempt %d/%d): %s",
                        tts_model,
                        attempt,
                        max_retries,
                        exc,
                    )
                    if "429" in err_str or "Too Many Requests" in err_str or "RESOURCE_EXHAUSTED" in err_str:
                        raise
                    if "404" in err_str or "NOT_FOUND" in err_str:
                        break
                    if attempt < max_retries:
                        time.sleep(2 * attempt)

        raise RuntimeError(f"Gemini TTS failed: {last_err}")

    @staticmethod
    def _write_pcm_wav(dest_wav: Path, pcm_bytes: bytes, sample_rate: int = 24000) -> None:
        """Wrap raw 16-bit mono PCM bytes into a standard WAV container."""
        # If the payload already has a RIFF/WAV header, write it directly.
        if pcm_bytes[:4] == b"RIFF":
            dest_wav.write_bytes(pcm_bytes)
            return
        with wave.open(str(dest_wav), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)  # 16-bit signed PCM
            wf.setframerate(sample_rate)
            wf.writeframes(pcm_bytes)

    def _synthesize_edge(self, text: str, dest_mp3: Path) -> None:
        """Run edge-tts safely even if called from inside an active asyncio event loop."""
        pct = int(round((self._speed - 1.0) * 100))
        rate_str = f"{pct:+d}%"

        async def _save() -> None:
            communicate = edge_tts.Communicate(text=text, voice=self._edge_voice, rate=rate_str, boundary="WordBoundary")
            await communicate.save(str(dest_mp3),str(dest_mp3)+".words")

        try:
            asyncio.get_running_loop()
            # Already inside a running loop (e.g. Streamlit/Jupyter): execute in worker thread.
            with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
                pool.submit(lambda: asyncio.run(_save())).result()
        except RuntimeError:
            asyncio.run(_save())

        if not dest_mp3.exists() or dest_mp3.stat().st_size == 0:
            raise IOError(f"Edge TTS failed to write audio file: {dest_mp3}")


def _apply_audio_speed(audio_path: Path, speed: float) -> None:
    """Apply pitch-preserving FFmpeg atempo speed adjustment in place."""
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        try:
            import imageio_ffmpeg

            ffmpeg_bin = imageio_ffmpeg.get_ffmpeg_exe()
        except Exception:
            return

    tmp_out = audio_path.with_name(f"{audio_path.stem}_spd{audio_path.suffix}")
    cmd = [
        ffmpeg_bin,
        "-y",
        "-i",
        str(audio_path),
        "-filter:a",
        f"atempo={speed:.3f}",
        str(tmp_out),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if res.returncode == 0 and tmp_out.exists() and tmp_out.stat().st_size > 0:
        tmp_out.replace(audio_path)
    else:
        tmp_out.unlink(missing_ok=True)


def probe_audio_duration(audio_path: Path) -> float:
    """Measure exact audio duration in seconds using wave (for WAV) or ffprobe."""
    if audio_path.suffix.lower() == ".wav":
        try:
            with wave.open(str(audio_path), "rb") as wf:
                frames = wf.getnframes()
                rate = wf.getframerate()
                if rate > 0:
                    return max(0.5, frames / float(rate))
        except wave.Error:
            pass

    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-show_entries",
        "format=duration",
        "-of",
        "default=noprint_wrappers=1:nokey=1",
        str(audio_path),
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if result.returncode == 0 and result.stdout.strip():
        return max(0.5, float(result.stdout.strip()))

    # Fallback to MoviePy if ffprobe is unavailable on PATH
    from moviepy import AudioFileClip

    with AudioFileClip(str(audio_path)) as clip:
        return max(0.5, float(clip.duration))
