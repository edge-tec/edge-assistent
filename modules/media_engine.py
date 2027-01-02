"""Unified Media Engine: Pexels/Pixabay + AI Ken Burns + Cloned/Edge TTS + Viral ASS + Watermark + BGM Ducking."""

from __future__ import annotations

import asyncio
import concurrent.futures
import logging
import json
import re
import shutil
import subprocess
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import edge_tts
import requests
from moviepy import CompositeVideoClip, AudioFileClip, ColorClip, VideoClip, VideoFileClip, concatenate_videoclips, vfx

from config.settings import Settings
from modules.studio_tools import encode, preflight, repeated, shot_print
from modules.free_media import FreeMediaClient
from modules.video_checks import VideoLibrary, digest
from modules.script_generator import GeneratedScript, ScriptScene
from src.ffmpeg_tools import resolve_ffmpeg
from src.ai_visuals import AIImageGenerator, render_ken_burns_clip
from src.models import Scene as LegacyScene
from src.models import SceneAsset as LegacySceneAsset
from src.subtitles import generate_srt, generate_viral_ass
from src.voice_cloner import VoiceCloneManager
from src.voiceover import VoiceoverGenerator

logger = logging.getLogger(__name__)


class BaseTTSProvider(ABC):
    """Abstract base class for pluggable text-to-speech engines."""

    @abstractmethod
    def synthesize(self, text: str, output_stem: Path) -> tuple[Path, float]:
        """Generate spoken audio and return (audio_path, duration_seconds)."""


class EdgeTTSProvider(BaseTTSProvider):
    """Free Microsoft Edge Neural TTS provider."""

    def __init__(self, voice: str = "bn-BD-PradeepNeural", rate: str = "+0%") -> None:
        self._voice = voice
        self._rate = rate

    def synthesize(self, text: str, output_stem: Path) -> tuple[Path, float]:
        cleaned = " ".join(text.strip().split())
        if not cleaned:
            raise ValueError("Cannot synthesize empty narration.")
        dest_mp3 = output_stem.with_suffix(".mp3")
        dest_mp3.parent.mkdir(parents=True, exist_ok=True)

        async def _run() -> None:
            from modules.media_connection import save_speech
            await save_speech(cleaned, self._voice, self._rate, dest_mp3, str(dest_mp3)+".words")

        try:
            asyncio.get_running_loop()
            with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
                pool.submit(lambda: asyncio.run(_run())).result()
        except RuntimeError:
            asyncio.run(_run())

        if not dest_mp3.exists() or dest_mp3.stat().st_size == 0:
            raise IOError(f"EdgeTTS failed writing {dest_mp3}")
        return dest_mp3, _probe_audio_duration(dest_mp3)


class ClonedOrEdgeTTSProvider(BaseTTSProvider):
    """Automatically uses the saved default Cloned Voice (Gemini Voice Replication) with EdgeTTS fallback."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        cloned_id = ""
        if settings.use_cloned_voice:
            default_profile = VoiceCloneManager(settings.voices_dir).get_default_profile()
            if default_profile:
                cloned_id = default_profile.voice_id
                logger.info("MediaEngine using saved Cloned Voice '%s' (%s).", default_profile.name, cloned_id)

        self.voice_id = cloned_id
        self.edge_voice = settings.tts_voice
        if settings.content_language.casefold() in ("bangla","bengali","বাংলা","bn") and not self.edge_voice.lower().startswith("bn-"):
            self.edge_voice = "bn-BD-PradeepNeural"
        elif settings.content_language.casefold()=="english" and self.edge_voice.lower().startswith("bn-"):
            self.edge_voice = "en-US-AndrewNeural"
        self._engine = VoiceoverGenerator(
            gemini_api_key=settings.gemini_api_key,
            provider="cloned" if cloned_id else "edge",
            cloned_voice_id=cloned_id,
            edge_voice=self.edge_voice,
        )

    def synthesize(self, text: str, output_stem: Path) -> tuple[Path, float]:
        return self._engine.synthesize(text, output_stem)


def screen_footage(path, orientation):
    """Check decoded dimensions, temporal change and exposure before caching stock."""
    try:
        probe = subprocess.run(["ffprobe","-v","error","-select_streams","v:0",
            "-show_entries","stream=width,height:format=duration","-of","json",str(path)],
            capture_output=True,check=True,timeout=15)
        data = json.loads(probe.stdout)
        stream = data["streams"][0]
        w,h = stream["width"],stream["height"]
        seconds = float(data["format"]["duration"])
        if orientation == "portrait":
            w,h = h,w
        if w < 1280 or h < 720 or seconds < 2:
            return []
        frames = shot_print(path,seconds)
        pixels = [bytes.fromhex(frame) for frame in frames]
        if len(pixels)!=3 or any(max(f)-min(f)<22 or not 12<sum(f)/len(f)<244 for f in pixels):
            return []
        if max(sum(abs(a-b) for a,b in zip(x,y))/len(x) for x,y in zip(pixels,pixels[1:])) < 1.2:
            return []
        return frames
    except (OSError,subprocess.SubprocessError,ValueError,KeyError,IndexError,TypeError):
        return []


class StockClient:
    """Fetches watermark-free HD stock video clips from Pexels and/or Pixabay."""

    def __init__(self, pexels_key: str = "", pixabay_key: str | tuple[str,...] = "", timeout: int = 25, *, db_path=None) -> None:
        self._pexels_key = pexels_key.strip()
        from modules.pixabay import Pixabay
        self.pixabay = Pixabay(pixabay_key,db_path)
        self._pixabay_key = self.pixabay.keys
        self._timeout = timeout
        self._used_ids: set[str] = set()
        self.sources = {}
        self.frames = []
        self.rejected = set()

    @staticmethod
    def _rank(hit, asset, query, orientation, duration):
        """Prefer relevant subjects, usable crop area and enough continuous footage."""
        w, h = int(asset.get("width") or hit.get("width") or 0), int(asset.get("height") or hit.get("height") or 0)
        tw, th = (1080,1920) if orientation == "portrait" else (1920,1080)
        ratio = w * th / (max(1,h) * tw)
        crop = min(ratio, 1/max(.001,ratio))
        scale = min(w/tw, h/th)
        seconds = float(hit.get("duration") or 0)
        tags = str(hit.get("tags") or hit.get("url") or "").lower()
        terms = set(re.findall(r"[a-z0-9]+",query.lower()))
        match = len(terms.intersection(re.findall(r"[a-z0-9]+",tags))) / max(1,len(terms))
        return 40*match + 30*crop + 15*min(1,scale) + 15*min(1,seconds/max(1,duration)) - min(5,max(0,scale-1))

    def fetch(self, primary: str, fallback: str, orientation: str, dest_mp4: Path,
              duration: float = 0, restricted=(), *, strict=False, allowed_pages=None) -> Path | None:
        for query in dict.fromkeys((primary.strip(), fallback.strip())):
            if not query:
                continue
            for provider, key in (("Pixabay",self._pixabay_key), ("Pexels",self._pexels_key)):
                if not key:
                    continue
                pixabay = provider == "Pixabay"
                try:
                    if pixabay:
                        hits = self.pixabay.search(query, timeout=self._timeout)
                    else:
                        resp = requests.get("https://api.pexels.com/videos/search", headers={"Authorization":key},
                            params={"query":query,"orientation":orientation,"per_page":12},timeout=self._timeout)
                        resp.raise_for_status()
                        hits = resp.json().get("videos", [])
                except (requests.RequestException, ValueError) as exc:
                    logger.warning("%s search failed (%s)",provider,type(exc).__name__)
                    continue
                candidates = []
                for hit in hits:
                    uid = ("pb_" if pixabay else "px_") + str(hit.get("id"))
                    if not hit.get("id") or uid in self._used_ids or uid in restricted:
                        continue
                    page = hit.get("pageURL" if pixabay else "url","")
                    if allowed_pages is not None and page not in allowed_pages:
                        continue
                    tags = (hit.get("tags") or hit.get("url") or "").lower()
                    terms = set(re.findall("[a-z0-9]+",query.casefold())) - {"video","footage","shot","4k"}
                    if strict:
                        terms -= {"aerial","landscape","closeup","close","up","wide","camera","view","slow","motion","real","cinematic","hd"}
                    if strict:
                        from urllib.parse import urlsplit
                        domain = "pixabay.com" if pixabay else "pexels.com"
                        parsed = urlsplit(page)
                        host = parsed.hostname or ""
                        if parsed.scheme != "https" or not (host == domain or host.endswith("."+domain)):
                            continue
                        words = set(re.findall(r"[a-z0-9]+",tags))
                        if not pixabay:
                            words -= {"www","com","pexels","video","videos"}
                        if not terms or not words.intersection(terms) or words.intersection({
                            "animation","animated","render","rendered","cgi","cartoon","illustration",
                            "abstract","ai","generated","3d","greenscreen","mockup","vfx"}):
                            continue
                    if terms and tags and not terms.intersection(re.findall("[a-z0-9]+",tags)):
                        continue
                    assets = (hit.get("videos") or {}).values() if pixabay else hit.get("video_files",[])
                    for asset in assets:
                        url = asset.get("url" if pixabay else "link")
                        if not url or (not pixabay and asset.get("file_type") != "video/mp4"):
                            continue
                        try:
                            score = self._rank(hit,asset,query,orientation,duration)
                        except (TypeError,ValueError):
                            continue
                        candidates.append((score,uid,url,hit))
                # Try different shots before different encodings of the same shot.
                distinct = {}
                for entry in sorted(candidates,key=lambda item:item[0],reverse=True):
                    distinct.setdefault(entry[1],entry)
                for score, uid, url, hit in list(distinct.values())[:4]:
                    if uid in self.rejected:
                        continue
                    try:
                        self._download(url,dest_mp4)
                        if strict:
                            frames = screen_footage(dest_mp4,orientation)
                        else:
                            frames = shot_print(dest_mp4,hit.get("duration")) if dest_mp4.exists() else []
                        if (strict or dest_mp4.exists()) and (not frames or repeated(frames,self.frames)):
                            self.rejected.add(uid)
                            continue
                        self.frames.append(frames)
                    except (OSError,requests.RequestException) as exc:
                        logger.warning("%s download failed (%s)",provider,type(exc).__name__)
                        continue
                    self._used_ids.add(uid)
                    self.sources[dest_mp4.name] = {"provider":provider,"id":uid,"query":query,
                        "frames":frames,"license":provider+" provider terms",
                        "license_page":"https://pixabay.com/service/license-summary/" if pixabay else "https://www.pexels.com/license/",
                        "page":hit.get("pageURL" if pixabay else "url",""),"match_score":round(score,1),
                        "clip_seconds":hit.get("duration"),"scene_seconds":round(duration,2)}
                    return dest_mp4
        return None

    def _download(self, url: str, dest: Path) -> None:
        dest.parent.mkdir(parents=True, exist_ok=True)
        with requests.get(url, stream=True, timeout=self._timeout) as resp:
            resp.raise_for_status()
            with dest.open("wb") as fh:
                for chunk in resp.iter_content(chunk_size=65536):
                    if chunk:
                        fh.write(chunk)
        if not dest.exists() or dest.stat().st_size == 0:
            raise IOError(f"Empty download: {dest}")


@dataclass
class RenderedMedia:
    """Output artifacts from MediaEngine.render()."""

    video_path: Path
    subtitle_path: Path
    duration_sec: float


@dataclass
class _SceneMedia:
    scene: ScriptScene
    audio_path: Path
    duration: float
    video_path: Path | None
    image_path: Path | None = None


class MissingVisuals(RuntimeError):
    """Retry only scenes without usable visuals."""

    def __init__(self, scenes, folder):
        self.scenes = scenes
        self.folder = folder
        super().__init__("Footage missing or unreadable in scenes " + ", ".join(map(str,scenes)))


class MediaEngine:
    """Renders Short (9:16) & Long (16:9) MP4s with Cloned/Edge TTS, AI Ken Burns, Viral ASS, Watermark & BGM."""

    def __init__(self, settings: Settings, tts_provider: BaseTTSProvider | None = None) -> None:
        self._settings = settings
        self._tts = tts_provider or ClonedOrEdgeTTSProvider(settings)
        self._ai_img = (
            AIImageGenerator(api_key=settings.gemini_api_key)
            if not settings.footage_only and settings.gemini_api_key and settings.ai_visuals_mode != "off"
            else None
        )

    def render(self, script: GeneratedScript, run_dir: Path, require_visuals: bool = False) -> RenderedMedia:
        """Download clips / generate AI Ken Burns visuals, synthesize voice, build Viral ASS/SRT, mix BGM & render."""
        run_dir.mkdir(parents=True, exist_ok=True)
        temp_dir = run_dir / "temp"
        temp_dir.mkdir(parents=True, exist_ok=True)

        is_short = script.format == "short"
        width, height = (1080, 1920) if is_short else (1920, 1080)
        orientation = "portrait" if is_short else "landscape"
        fps = 30

        stock = StockClient(self._settings.pexels_api_key,self._settings.all_pixabay_keys(),db_path=self._settings.db_path)
        free_media = FreeMediaClient(
            unsplash_key=self._settings.unsplash_access_key,
            freesound_key=self._settings.freesound_api_key,
            enable_wikimedia=self._settings.enable_wikimedia_commons,
            enable_openverse=self._settings.enable_openverse,
        )
        scene_items: list[_SceneMedia] = []

        library = VideoLibrary(self._settings)
        with library.db.connect() as db:
            restricted = {row[0] for row in db.execute("SELECT source FROM restricted_sources")}
        pending = run_dir/"pending.json"
        staging = temp_dir/"pending.tmp"
        staging.write_text(json.dumps(dict(script=script.model_dump(),skills=script._skills,profile=self._settings.video_profile,
            footage_only=self._settings.footage_only,transition=self._settings.transition,
            language=self._settings.content_language),ensure_ascii=False),encoding="utf8")
        staging.replace(pending)
        signature = ["word-timing-stock-v3",script.format,self._settings.content_language,self._settings.tts_voice, self._settings.use_cloned_voice,
                     getattr(self._tts, "voice_id", "") if isinstance(self._tts, ClonedOrEdgeTTSProvider) else "",
                     self._settings.ai_visuals_mode, self._settings.footage_only]
        require_visuals = require_visuals or self._settings.footage_only
        checkpoint = temp_dir / "scenes.json"
        completed = {}
        if checkpoint.exists():
            try:
                parsed = json.loads(checkpoint.read_text())
                if isinstance(parsed,dict):
                    completed = {k:v for k,v in parsed.items() if isinstance(v,dict)
                                 and isinstance(v.get("files"),list) and len(v["files"])==3
                                 and isinstance(v.get("checksums"),list) and len(v["checksums"])==3
                                 and v["files"][0] and any(v["files"][1:])
                                 and v.get("scene") and v.get("duration") and "source" in v}
            except (ValueError,OSError):
                logger.warning("Incomplete scene checkpoint. Rebuilding assets.")
        # Reserve later shots before replacing an earlier scene on retry.
        reserved = {(v.get("source") or {}).get("id") for v in completed.values()
                    if v.get("signature")==signature}
        stock.frames = [v["source"]["frames"] for v in completed.values()
                        if v.get("signature")==signature and (v.get("source") or {}).get("frames")]
        for idx,scene in enumerate(script.scenes,1):
            saved = completed.get(str(idx))
            if (saved and saved.get("signature") == signature and saved["scene"] == scene.model_dump()
                    and (saved.get("source") or {}).get("id") not in restricted):
                files = [temp_dir / name if name else None for name in saved["files"]]
                if all(f is None or (f.resolve().parent == temp_dir.resolve() and f.is_file() and digest(f)==checksum)
                       for f,checksum in zip(files,saved["checksums"])):
                    scene_items.append(_SceneMedia(scene,files[0],saved["duration"],files[1],files[2]))
                    if saved["source"]:
                        stock.sources[(files[1] or files[2]).name] = saved["source"]
                        stock._used_ids.add(saved["source"]["id"])
                        free_media._used_ids.add(saved["source"]["id"])
                    continue
            if saved:
                old_source = saved.get("source") or {}
                reserved.discard(old_source.get("id"))
                if old_source.get("frames") in stock.frames:
                    stock.frames.remove(old_source["frames"])
            stem = temp_dir / f"scene_{idx:02d}_voice"
            try:
                audio_path, duration = self._tts.synthesize(scene.narration, stem)
            except Exception:
                if not isinstance(self._tts,(ClonedOrEdgeTTSProvider,EdgeTTSProvider)):
                    raise
                from modules.video_providers import ProvidersWaiting
                raise ProvidersWaiting(120)
            if isinstance(self._tts,(ClonedOrEdgeTTSProvider,EdgeTTSProvider)):
                from modules.narration_quality import leveled_file
                audio_path,duration = leveled_file(audio_path,stem)
            clip_path: Path | None = None
            img_path: Path | None = None

            if self._settings.footage_only or self._settings.ai_visuals_mode != "always":
                clip_path = stock.fetch(
                    primary=scene.visual_query, duration=duration, restricted=restricted | reserved,
                    fallback=scene.fallback_query,
                    orientation=orientation, strict=self._settings.footage_only,
                    dest_mp4=temp_dir / f"scene_{idx:02d}_clip.mp4",
                )

            if not self._settings.footage_only and clip_path is None and self._settings.ai_visuals_mode != "always":
                photo_path, photo_meta = free_media.fetch_photo(
                    primary=scene.visual_query,
                    fallback=scene.fallback_query,
                    orientation=orientation,
                    dest_img=temp_dir / f"scene_{idx:02d}_photo",
                    restricted=restricted | reserved,
                )
                if photo_path is not None:
                    img_path = photo_path
                    if photo_meta:
                        photo_meta["sha256"] = digest(photo_path)
                        if any(photo_meta["sha256"]==s.get("sha256") for s in stock.sources.values()):
                            img_path = None
                        else:
                            stock.sources[photo_path.name] = photo_meta

            if not self._settings.footage_only and clip_path is None and img_path is None and self._ai_img is not None and self._settings.ai_visuals_mode in ("fallback", "always"):
                img_path = self._ai_img.generate_scene_image(
                    visual_query=scene.visual_query + (" · " + scene.art_direction if scene.art_direction else ""),
                    narration=scene.narration,
                    orientation=orientation,
                    dest_png=temp_dir / f"scene_{idx:02d}_ai.png",
                )

            scene_items.append(
                _SceneMedia(scene=scene, audio_path=audio_path, duration=duration, video_path=clip_path, image_path=img_path)
            )

            files = [audio_path,clip_path,img_path]
            if clip_path or img_path:
                completed[str(idx)] = {"signature":signature,"scene":scene.model_dump(),"duration":duration,
                    "files":[f.name if f else None for f in files],
                    "checksums":[digest(f) if f else None for f in files],
                    "source":stock.sources.get((clip_path or img_path).name)}
                staging = checkpoint.with_suffix(".tmp")
                staging.write_text(json.dumps(completed))
                staging.replace(checkpoint)

        if require_visuals and any(not i.video_path and not i.image_path for i in scene_items):
            error = MissingVisuals([i for i,item in enumerate(scene_items,1) if not item.video_path and not item.image_path],run_dir)
            error.stock_reset = stock.pixabay.rate_wait()
            error.seconds = error.stock_reset or 120
            raise error

        slug = re.sub(r"[^a-zA-Z0-9]+", "_", script.title.lower()).strip("_")[:40] or "video"
        raw_mp4 = temp_dir / f"{slug}_raw.mp4"
        final_mp4 = run_dir / f"{slug}.mp4"

        transition = self._settings.transition
        if transition not in ("cut","fade","dissolve"):
            transition = "cut" if is_short else "dissolve"
        # A failed final mix can reuse the exact pre-caption edit, including decoder timing.
        cache = temp_dir/"base.json"
        key = [transition,width,height,fps,[completed.get(str(i),{}).get("checksums") for i in range(1,len(scene_items)+1)]]
        previous = {}
        if cache.is_file() and raw_mp4.is_file():
            try:
                previous = json.loads(cache.read_text())
            except (ValueError,OSError):
                pass
        complete = all(i.video_path or i.image_path for i in scene_items)
        if (complete and isinstance(previous,dict) and previous.get("key")==key
                and previous.get("sha")==digest(raw_mp4) and len(previous.get("seconds",[]))==len(scene_items)):
            for item,seconds in zip(scene_items,previous["seconds"]):
                item.duration = seconds
        else:
            self._assemble_base_mp4(scene_items, width, height, fps, temp_dir, raw_mp4, transition)
            if all(i.video_path or i.image_path for i in scene_items) and raw_mp4.is_file():
                staging = cache.with_suffix(".tmp")
                staging.write_text(json.dumps(dict(key=key,sha=digest(raw_mp4),seconds=[s.duration for s in scene_items])))
                staging.replace(cache)
        if require_visuals:
            invalid = [str(i) for i,item in enumerate(scene_items,1) if not item.video_path and not item.image_path]
            if invalid:
                for key in invalid:
                    completed.pop(key,None)
                checkpoint.write_text(json.dumps(completed))
                raise MissingVisuals(invalid,run_dir)
        # Build SRT + Viral Word-by-Word ASS subtitles
        legacy_assets = [
            LegacySceneAsset(
                scene=LegacyScene(
                    scene_number=s.scene.scene_number,
                    section=s.scene.section,
                    narration=s.scene.narration,
                    visual_query=s.scene.visual_query,
                    fallback_query=s.scene.fallback_query,
                ),
                audio_path=s.audio_path,
                audio_duration=s.duration,
                video_path=s.video_path,
                image_path=s.image_path,
            )
            for s in scene_items
        ]

        srt_path = generate_srt(legacy_assets, run_dir / "subtitles.srt", max_chars_per_cue=34 if is_short else 52)
        sub_font = "Noto Sans Bengali" if self._settings.content_language.casefold() in ("bangla","bengali","বাংলা","bn") else "Arial"
        if self._settings.subtitle_style == "viral":
            burn_sub = generate_viral_ass(
                scene_assets=legacy_assets,
                output_path=run_dir / "subtitles.ass",
                width=width,
                height=height,
                font_name=sub_font,
                position=self._settings.subtitle_position,
                highlight_color=self._settings.subtitle_highlight_color,
                words_per_group=2 if self._settings.video_profile=="reels" else (3 if is_short else 4),
            )
        else:
            burn_sub = srt_path

        effective_bgm = self._settings.bgm_path
        if not effective_bgm or not effective_bgm.is_file():
            effective_bgm = None

        self._postprocess_ffmpeg(
            raw_mp4=raw_mp4,
            sub_path=burn_sub,
            sub_font=sub_font,
            bgm_path=effective_bgm,
            watermark_path=self._settings.watermark_path,
            width=width,
            final_mp4=final_mp4,
        )

        from src.subtitles import speech_marks
        sources = {"skills":script._skills,"script_check":preflight(script.scenes,self._settings.video_profile if self._settings.video_profile!="auto" else script.format),
                   "word_timed_scenes":[i for i,item in enumerate(legacy_assets,1) if speech_marks(item)],
                   "transition":transition, "profile":self._settings.video_profile,
                   "scene_seconds":[round(item.duration,2) for item in scene_items],
                   "stock":list(stock.sources.values()),
                   "generated_images":sum(bool(i.image_path and i.image_path.name not in stock.sources) for i in scene_items),
                   "missing_visuals":sum(not i.video_path and not i.image_path for i in scene_items),
                   "voice":"cloned or synthesized" if self._settings.use_cloned_voice else "synthesized",
                   "music":effective_bgm.name if effective_bgm else None,
                   "music_sha":digest(self._settings.bgm_path) if self._settings.bgm_path and self._settings.bgm_path.is_file() else None,
                   "watermark":self._settings.watermark_path.name if self._settings.watermark_path else None}
        library.scan(final_mp4,sources)
        (run_dir/"script.json").write_text(script.model_dump_json(indent=2),encoding="utf-8")
        pending.unlink(missing_ok=True)
        shutil.rmtree(temp_dir, ignore_errors=True)
        total_dur = sum(s.duration for s in scene_items)
        logger.info("Rendered unified MP4 -> %s (%.1fs)", final_mp4, total_dur)
        return RenderedMedia(video_path=final_mp4, subtitle_path=srt_path, duration_sec=total_dur)

    @staticmethod
    def _assemble_base_mp4(
        scene_items: list[_SceneMedia],
        width: int,
        height: int,
        fps: int,
        temp_dir: Path,
        output_mp4: Path,
        transition: str = "fade",
    ) -> None:
        opened_v: list[VideoClip] = []
        opened_a: list[AudioFileClip] = []
        segments: list[VideoClip] = []
        total = len(scene_items)

        try:
            for idx, item in enumerate(scene_items):
                audio = AudioFileClip(str(item.audio_path))
                opened_a.append(audio)
                item.duration = dur = float(audio.duration)

                visual: VideoClip | None = None
                if item.video_path and item.video_path.exists():
                    try:
                        raw = VideoFileClip(str(item.video_path)).without_audio()
                        opened_v.append(raw)
                        fitted = _fit_cover(raw, width, height)
                        visual = fitted.with_effects([vfx.Loop(duration=dur)]) if fitted.duration < dur else fitted.subclipped(0, dur)
                    except Exception as exc:
                        logger.warning("Corrupt clip for scene %d (%s).", item.scene.scene_number, exc)

                if visual is None and item.image_path and item.image_path.exists():
                    kb_path = render_ken_burns_clip(
                        image_path=item.image_path,
                        duration=dur,
                        width=width,
                        height=height,
                        fps=fps,
                        output_mp4=temp_dir / f"scene_{item.scene.scene_number:02d}_kb.mp4",
                        zoom_in=(idx % 2 == 0),
                    )
                    if kb_path and kb_path.exists():
                        kb_clip = VideoFileClip(str(kb_path)).without_audio()
                        opened_v.append(kb_clip)
                        visual = kb_clip.with_duration(dur)

                if visual is None:
                    item.video_path = item.image_path = None
                    visual = ColorClip(size=(width, height), color=(18, 22, 32), duration=dur)
                    opened_v.append(visual)

                if transition == "dissolve" and segments:
                    # Blend from the prior frame without overlapping speech or shifting subtitles.
                    previous = segments[-1]
                    blend = min(0.28, dur/3)
                    still = previous.to_ImageClip(t=max(0,previous.duration-1/fps)).without_audio().with_duration(blend)
                    visual = CompositeVideoClip([still, visual.with_effects([vfx.CrossFadeIn(blend)])],
                                                size=(width,height), bg_color=(0,0,0)).with_duration(dur)
                    opened_v.append(visual)
                if transition == "fade" and dur > 0.7:
                    fades = []
                    if idx > 0:
                        fades.append(vfx.FadeIn(0.22))
                    if idx < total - 1:
                        fades.append(vfx.FadeOut(0.22))
                    if fades:
                        visual = visual.with_effects(fades)

                segments.append(visual.with_audio(audio).with_duration(dur))

            final_clip = concatenate_videoclips(segments, method="compose")
            opened_v.append(final_clip)
            final_clip.write_videofile(
                str(output_mp4),
                fps=fps,
                codec="libx264",
                audio_codec="aac",
                audio_bitrate="192k",
                preset="medium",
                threads=4,
                logger=None,
            )
        finally:
            for c in reversed(segments):
                _safe_close(c)
            for c in reversed(opened_v):
                _safe_close(c)
            for a in reversed(opened_a):
                _safe_close(a)

    @staticmethod
    def _postprocess_ffmpeg(
        raw_mp4: Path,
        sub_path: Path,
        sub_font: str,
        bgm_path: Path | None,
        watermark_path: Path | None,
        width: int,
        final_mp4: Path,
    ) -> None:
        ffmpeg_bin = resolve_ffmpeg()
        if not ffmpeg_bin:
            raise RuntimeError("FFmpeg is required for subtitle rendering.")

        inputs = ["-i", str(raw_mp4)]
        next_idx = 1
        wm_idx: int | None = None
        if watermark_path and watermark_path.exists():
            inputs.extend(["-i", str(watermark_path)])
            wm_idx = next_idx
            next_idx += 1

        bgm_idx: int | None = None
        if bgm_path and bgm_path.exists():
            inputs.extend(["-stream_loop", "-1", "-i", str(bgm_path)])
            bgm_idx = next_idx
            next_idx += 1

        filters: list[str] = []
        v_cur = "0:v"

        if wm_idx is not None:
            wm_w = max(80, int(width * 0.13))
            filters.append(f"[{wm_idx}:v]scale={wm_w}:-1,format=rgba,colorchannelmixer=aa=0.75[wm]")
            filters.append(f"[{v_cur}][wm]overlay=W-w-36:36[v_wm]")
            v_cur = "v_wm"

        escaped_sub = str(sub_path.resolve()).replace("\\", "\\\\").replace(":", "\\:").replace("'", "\\'")
        if sub_path.suffix.lower() == ".ass":
            filters.append(f"[{v_cur}]ass='{escaped_sub}'[v_out]")
        else:
            style = (
                f"FontName={sub_font},FontSize=16,Bold=1,PrimaryColour=&H00FFFFFF,"
                "OutlineColour=&H00000000,BackColour=&H80000000,BorderStyle=1,Outline=2,Alignment=2,MarginV=45"
            )
            filters.append(f"[{v_cur}]subtitles='{escaped_sub}':force_style='{style}'[v_out]")

        if bgm_idx is not None:
            filters.append("[0:a]loudnorm=I=-16:TP=-2:LRA=9,aresample=48000,asplit=2[v_main][v_sc]")
            filters.append(f"[{bgm_idx}:a]loudnorm=I=-26:TP=-4:LRA=8,aresample=48000[bgm_v]")
            filters.append("[bgm_v][v_sc]sidechaincompress=threshold=0.025:ratio=5:attack=25:release=380[bgm_d]")
            filters.append("[v_main][bgm_d]amix=inputs=2:duration=first:normalize=0,alimiter=limit=0.94:level=0:latency=1[a_out]")
            audio_map = "[a_out]"
            audio_args = ["-c:a", "aac", "-b:a", "192k"]
        else:
            filters.append("[0:a]highpass=f=65,loudnorm=I=-16:TP=-2:LRA=9,aresample=48000,aformat=sample_fmts=s16[a_out]")
            audio_map = "[a_out]"
            audio_args = ["-c:a", "aac", "-b:a", "192k"]

        staged = raw_mp4.parent / "postprocessed.mp4"
        cmd = [
            ffmpeg_bin,
            "-y",
            *inputs,
            "-filter_complex",
            ";".join(filters),
            "-map",
            "[v_out]",
            "-map",
            audio_map,
            "-c:v",
            "libx264",
            "-preset",
            "medium",
            "-crf",
            "20",
            *audio_args,
            # Audio is already bounded by the narration. -shortest can drop final frames.
            "-movflags",
            "+faststart",
            str(staged),
        ]
        from modules.video_providers import InterruptedRender
        try:
            res = encode(cmd,timeout=3600)
        except subprocess.TimeoutExpired as exc:
            raise InterruptedRender("Video post-processing timed out") from exc
        if res.returncode != 0 or not staged.is_file() or not staged.stat().st_size:
            raise InterruptedRender("Video post-processing failed. Raw video retained.")
        staged.replace(final_mp4)


def _fit_cover(clip: VideoClip, target_w: int, target_h: int) -> VideoClip:
    w, h = clip.size
    if w <= 0 or h <= 0:
        return clip.resized((target_w, target_h))
    scale = max(target_w / w, target_h / h)
    nw, nh = int(round(w * scale)), int(round(h * scale))
    return clip.resized((nw, nh)).cropped(x_center=nw / 2, y_center=nh / 2, width=target_w, height=target_h)


def _probe_audio_duration(audio_path: Path) -> float:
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
    res = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if res.returncode == 0 and res.stdout.strip():
        return max(0.5, float(res.stdout.strip()))
    with AudioFileClip(str(audio_path)) as c:
        return max(0.5, float(c.duration))


def _safe_close(obj: Any) -> None:
    fn = getattr(obj, "close", None)
    if callable(fn):
        try:
            fn()
        except Exception:
            pass
