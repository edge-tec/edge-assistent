"""Persistent Gemini Voice Replication (Voice Cloning) manager."""

from __future__ import annotations

import base64
import json
import logging
import re
import shutil
import subprocess
import tempfile
from contextlib import ExitStack
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path

from google import genai

logger = logging.getLogger(__name__)

CONSENT_STATEMENT_EN = (
    "I am the owner of this voice and I consent to Google using this voice "
    "to create a synthetic voice model."
)

CLONE_TTS_MODEL = "gemini-3.8-flash-tts"


@dataclass
class ClonedVoiceProfile:
    """Metadata for a saved persistent cloned voice."""

    name: str
    voice_id: str
    model: str
    created_at: str
    source_wav: str
    is_default: bool = False


class VoiceCloneManager:
    """Creates, stores, lists, and deletes persistent Gemini replicated voices."""

    def __init__(self, voices_dir: Path | str = "voices") -> None:
        self._voices_dir = Path(voices_dir)
        self._voices_dir.mkdir(parents=True, exist_ok=True)
        self._profiles_file = self._voices_dir / "profiles.json"

    def list_profiles(self) -> list[ClonedVoiceProfile]:
        """Return all locally saved cloned voice profiles."""
        if not self._profiles_file.exists():
            return []
        try:
            raw = json.loads(self._profiles_file.read_text(encoding="utf-8"))
            return [ClonedVoiceProfile(**item) for item in raw]
        except Exception as exc:
            logger.warning("Failed reading voice profiles (%s): %s", self._profiles_file, exc)
            return []

    def get_default_profile(self) -> ClonedVoiceProfile | None:
        """Return the default cloned voice profile, or the first saved profile if any."""
        profiles = self.list_profiles()
        for profile in profiles:
            if profile.is_default:
                return profile
        return profiles[0] if profiles else None

    def get_by_name_or_id(self, identifier: str) -> ClonedVoiceProfile | None:
        """Find a saved cloned voice by display name or Gemini voice_id."""
        needle = identifier.strip().lower()
        for profile in self.list_profiles():
            if profile.voice_id.lower() == needle or profile.name.lower() == needle:
                return profile
        return None

    def create_cloned_voice(
        self,
        api_key: str,
        display_name: str,
        source_audio_bytes: bytes,
        source_filename: str,
        consent_audio_bytes: bytes,
        consent_filename: str,
        set_as_default: bool = True,
    ) -> ClonedVoiceProfile:
        """
        Convert uploaded/recorded audio to 24kHz mono 16-bit WAV, register a persistent
        replicated voice with Gemini API (store=True), and save it locally.
        """
        if not api_key.strip():
            raise ValueError("Gemini API Key is required to create a cloned voice.")
        name_clean = display_name.strip()
        if not name_clean:
            raise ValueError("Voice profile name cannot be empty.")

        slug = re.sub(r"[^a-zA-Z0-9]+", "_", name_clean.lower()).strip("_") or "voice"
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        # Never reuse a folder belonging to another attempt, even within the same second.
        with ExitStack() as rollback:
            profile_dir = Path(tempfile.mkdtemp(prefix=f"{slug[:64]}_{stamp}_", dir=self._voices_dir))
            rollback.callback(shutil.rmtree, profile_dir)
            raw_source = profile_dir / f"raw_source{Path(source_filename).suffix or '.wav'}"
            raw_consent = profile_dir / f"raw_consent{Path(consent_filename).suffix or '.wav'}"
            raw_source.write_bytes(source_audio_bytes)
            raw_consent.write_bytes(consent_audio_bytes)

            source_wav = profile_dir / "source_24k.wav"
            consent_wav = profile_dir / "consent_24k.wav"
            _convert_to_24k_mono_wav(raw_source, source_wav)
            _convert_to_24k_mono_wav(raw_consent, consent_wav)

            # Clean raw uploads once converted
            raw_source.unlink(missing_ok=True)
            raw_consent.unlink(missing_ok=True)

            source_b64 = base64.b64encode(source_wav.read_bytes()).decode("utf-8")
            consent_b64 = base64.b64encode(consent_wav.read_bytes()).decode("utf-8")

            client = genai.Client(
                api_key=api_key.strip(),
                http_options={"api_version": "v1beta", "timeout": 60_000},
            )

            logger.info("Creating persistent Gemini replicated voice '%s'...", name_clean)
            replicated = client.voices.create(
                store=True,
                voice={
                    "model": CLONE_TTS_MODEL,
                    "type": "replicated",
                    "display_name": name_clean,
                    "replicated": {
                        "source_audio": {
                            "mime_type": "audio/wav",
                            "data": source_b64,
                        },
                        "consent_audio": {
                            "mime_type": "audio/wav",
                            "data": consent_b64,
                        },
                    },
                },
            )

            voice_id = getattr(replicated, "id", None) or getattr(replicated, "name", None)
            if not voice_id:
                raise RuntimeError(f"Gemini voices.create returned no voice ID: {replicated}")

            profiles = self.list_profiles()
            if set_as_default or not profiles:
                for existing in profiles:
                    existing.is_default = False

            new_profile = ClonedVoiceProfile(
                name=name_clean,
                voice_id=str(voice_id),
                model=CLONE_TTS_MODEL,
                created_at=datetime.now().isoformat(timespec="seconds"),
                source_wav=str(source_wav),
                is_default=set_as_default or not profiles,
            )
            profiles.append(new_profile)
            self._save_profiles(profiles)
            rollback.pop_all()
        logger.info("Saved cloned voice '%s' (%s)", new_profile.name, new_profile.voice_id)
        return new_profile

    def set_default(self, voice_id: str) -> None:
        """Mark a saved cloned voice as the default voice."""
        profiles = self.list_profiles()
        found = False
        for p in profiles:
            p.is_default = p.voice_id == voice_id
            if p.is_default:
                found = True
        if not found:
            raise ValueError(f"Voice profile not found: {voice_id}")
        self._save_profiles(profiles)

    def delete_profile(self, voice_id: str, api_key: str = "") -> None:
        """Remove a cloned voice profile locally (and attempt remote deletion if key given)."""
        profiles = self.list_profiles()
        kept: list[ClonedVoiceProfile] = []
        removed: ClonedVoiceProfile | None = None
        for p in profiles:
            if p.voice_id == voice_id:
                removed = p
            else:
                kept.append(p)

        if removed is None:
            return

        if api_key.strip():
            try:
                client = genai.Client(
                    api_key=api_key.strip(),
                    http_options={"api_version": "v1beta", "timeout": 20_000},
                )
                client.voices.delete(name=removed.voice_id)
            except Exception as exc:
                logger.warning("Remote voice delete skipped for %s: %s", removed.voice_id, exc)

        # Clean up stored WAV folder
        src_path = Path(removed.source_wav)
        if src_path.parent.exists() and src_path.parent.resolve().parent == self._voices_dir.resolve():
            shutil.rmtree(src_path.parent, ignore_errors=True)

        if kept and not any(p.is_default for p in kept):
            kept[0].is_default = True
        self._save_profiles(kept)

    def _save_profiles(self, profiles: list[ClonedVoiceProfile]) -> None:
        payload = [asdict(p) for p in profiles]
        with tempfile.NamedTemporaryFile(dir=self._voices_dir, delete=False, mode="w", encoding="utf-8") as tmp:
            staging = Path(tmp.name)
        try:
            staging.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
            staging.replace(self._profiles_file)
        finally:
            staging.unlink(missing_ok=True)


def _convert_to_24k_mono_wav(input_path: Path, output_wav: Path) -> None:
    """Convert any audio recording to 24kHz mono 16-bit PCM WAV using FFmpeg."""
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        try:
            import imageio_ffmpeg

            ffmpeg_bin = imageio_ffmpeg.get_ffmpeg_exe()
        except Exception as exc:
            raise RuntimeError("FFmpeg is required to convert voice recordings to WAV.") from exc

    cmd = [
        ffmpeg_bin,
        "-y",
        "-i",
        str(input_path),
        "-ac",
        "1",
        "-ar",
        "24000",
        "-sample_fmt",
        "s16",
        "-f",
        "wav",
        str(output_wav),
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if result.returncode != 0 or not output_wav.exists() or output_wav.stat().st_size == 0:
        raise RuntimeError(f"Failed converting audio to 24kHz mono WAV: {result.stderr[-400:]}")
