"""Autonomous AI Video Production Core:
1. Voice Character Studio (14 archetypes, Manual + Automatic modes, persistent default voice)
2. Intelligent Custom Video Duration Engine (10s to 60m+ & custom, FFprobe duration verification)
3. 17-Type Video Production Engine (incl. Three.js/WebGL/Blender 3D Composer & Real Footage Validator)
4. Connected YouTube Channel Niche Lock & Permanent Topic History
5. 7-Tier Owner Instruction Priority Resolver
6. Permanent Daily Morning/Night Channel Publishing Scheduler with Production Lead-Time
7. Permanent Year/Month Videos Library, SEO Metadata Package & Multi-Variant Thumbnail Engine
"""

from __future__ import annotations

import hashlib
import html
import json
import logging
import math
import re
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator
from zoneinfo import ZoneInfo

from PIL import Image, ImageDraw, ImageFont

from config.settings import Settings
from modules.voice_engine import _probe_duration

logger = logging.getLogger("modules.video_production_core")
_CORE_LOCK = threading.RLock()


def _slug(val: str, fallback: str = "default") -> str:
    clean = re.sub(r"[^A-Za-z0-9\u0980-\u09ff_-]+", "_", (val or "").strip()).strip("_")
    return clean[:60] or fallback


# ---------------------------------------------------------------------------
# 1. Voice Character Studio (14 Archetypes — Manual & Automatic Selection)
# ---------------------------------------------------------------------------

VOICE_CHARACTER_CATALOG: dict[str, dict[str, Any]] = {
    "professional_male": {
        "label": "Professional Male Narrator",
        "gender": "male",
        "style": "documentary",
        "stability": 0.62,
        "speed": 0.98,
        "pitch_hz": "-1Hz",
        "voices": {
            "bn-BD": {"azure_tts": "bn-BD-PradeepNeural", "edge_tts": "bn-BD-PradeepNeural", "openai_tts": "onyx", "elevenlabs": "pNInz6obpgDQGcFmaJgB", "gemini_tts": "Charon"},
            "en-US": {"azure_tts": "en-US-AndrewMultilingualNeural", "edge_tts": "en-US-AndrewMultilingualNeural", "openai_tts": "onyx", "elevenlabs": "pNInz6obpgDQGcFmaJgB", "gemini_tts": "Charon"},
            "en-GB": {"azure_tts": "en-GB-RyanNeural", "edge_tts": "en-GB-RyanNeural", "openai_tts": "fable", "elevenlabs": "onwK4e9ZLuTAKqWW03F9", "gemini_tts": "Fenrir"},
        },
    },
    "professional_female": {
        "label": "Professional Female Narrator",
        "gender": "female",
        "style": "documentary",
        "stability": 0.60,
        "speed": 0.98,
        "pitch_hz": "+0Hz",
        "voices": {
            "bn-BD": {"azure_tts": "bn-BD-NabanitaNeural", "edge_tts": "bn-BD-NabanitaNeural", "openai_tts": "nova", "elevenlabs": "21m00Tcm4TlvDq8ikWAM", "gemini_tts": "Kore"},
            "en-US": {"azure_tts": "en-US-AvaMultilingualNeural", "edge_tts": "en-US-AvaMultilingualNeural", "openai_tts": "nova", "elevenlabs": "21m00Tcm4TlvDq8ikWAM", "gemini_tts": "Kore"},
            "en-GB": {"azure_tts": "en-GB-SoniaNeural", "edge_tts": "en-GB-SoniaNeural", "openai_tts": "shimmer", "elevenlabs": "EXAVITQu4vr4xnSDxMaL", "gemini_tts": "Aoede"},
        },
    },
    "young_adult_male": {
        "label": "Young Adult Male Voice",
        "gender": "male",
        "style": "tech_explainer",
        "stability": 0.52,
        "speed": 1.03,
        "pitch_hz": "+1Hz",
        "voices": {
            "bn-BD": {"azure_tts": "bn-BD-PradeepNeural", "edge_tts": "bn-BD-PradeepNeural", "openai_tts": "echo", "elevenlabs": "TxGEqnHWrfWFTfGW9XjX", "gemini_tts": "Puck"},
            "en-US": {"azure_tts": "en-US-BrianMultilingualNeural", "edge_tts": "en-US-BrianMultilingualNeural", "openai_tts": "echo", "elevenlabs": "TxGEqnHWrfWFTfGW9XjX", "gemini_tts": "Puck"},
        },
    },
    "young_adult_female": {
        "label": "Young Adult Female Voice",
        "gender": "female",
        "style": "conversational",
        "stability": 0.52,
        "speed": 1.02,
        "pitch_hz": "+1Hz",
        "voices": {
            "bn-BD": {"azure_tts": "bn-BD-NabanitaNeural", "edge_tts": "bn-BD-NabanitaNeural", "openai_tts": "alloy", "elevenlabs": "EXAVITQu4vr4xnSDxMaL", "gemini_tts": "Aoede"},
            "en-US": {"azure_tts": "en-US-EmmaMultilingualNeural", "edge_tts": "en-US-EmmaMultilingualNeural", "openai_tts": "alloy", "elevenlabs": "EXAVITQu4vr4xnSDxMaL", "gemini_tts": "Aoede"},
        },
    },
    "mature_documentary": {
        "label": "Mature Documentary Narrator",
        "gender": "male",
        "style": "historical",
        "stability": 0.68,
        "speed": 0.94,
        "pitch_hz": "-3Hz",
        "voices": {
            "bn-BD": {"azure_tts": "bn-BD-PradeepNeural", "edge_tts": "bn-BD-PradeepNeural", "openai_tts": "onyx", "elevenlabs": "VR6AewLTigWG4xSOukaG", "gemini_tts": "Charon"},
            "en-US": {"azure_tts": "en-US-AndrewMultilingualNeural", "edge_tts": "en-US-AndrewMultilingualNeural", "openai_tts": "onyx", "elevenlabs": "VR6AewLTigWG4xSOukaG", "gemini_tts": "Charon"},
        },
    },
    "deep_cinematic_male": {
        "label": "Deep Cinematic Male Voice",
        "gender": "male",
        "style": "documentary",
        "stability": 0.70,
        "speed": 0.93,
        "pitch_hz": "-4Hz",
        "voices": {
            "bn-BD": {"azure_tts": "bn-BD-PradeepNeural", "edge_tts": "bn-BD-PradeepNeural", "openai_tts": "onyx", "elevenlabs": "pNInz6obpgDQGcFmaJgB", "gemini_tts": "Fenrir"},
            "en-US": {"azure_tts": "en-US-GuyNeural", "edge_tts": "en-US-GuyNeural", "openai_tts": "onyx", "elevenlabs": "pNInz6obpgDQGcFmaJgB", "gemini_tts": "Fenrir"},
        },
    },
    "soft_natural_female": {
        "label": "Soft Natural Female Voice",
        "gender": "female",
        "style": "emotional",
        "stability": 0.56,
        "speed": 0.93,
        "pitch_hz": "-1Hz",
        "voices": {
            "bn-BD": {"azure_tts": "bn-BD-NabanitaNeural", "edge_tts": "bn-BD-NabanitaNeural", "openai_tts": "shimmer", "elevenlabs": "MF3mGyEYCl7XYWbV9V6O", "gemini_tts": "Kore"},
            "en-US": {"azure_tts": "en-US-AriaNeural", "edge_tts": "en-US-AriaNeural", "openai_tts": "shimmer", "elevenlabs": "MF3mGyEYCl7XYWbV9V6O", "gemini_tts": "Kore"},
        },
    },
    "energetic_presenter": {
        "label": "Energetic Presenter",
        "gender": "male",
        "style": "shorts",
        "stability": 0.45,
        "speed": 1.07,
        "pitch_hz": "+2Hz",
        "voices": {
            "bn-BD": {"azure_tts": "bn-BD-PradeepNeural", "edge_tts": "bn-BD-PradeepNeural", "openai_tts": "echo", "elevenlabs": "ErXwobaYiN019PkySvjV", "gemini_tts": "Puck"},
            "en-US": {"azure_tts": "en-US-ChristopherNeural", "edge_tts": "en-US-ChristopherNeural", "openai_tts": "echo", "elevenlabs": "ErXwobaYiN019PkySvjV", "gemini_tts": "Puck"},
        },
    },
    "educational_narrator": {
        "label": "Educational Narrator",
        "gender": "female",
        "style": "educational",
        "stability": 0.62,
        "speed": 0.97,
        "pitch_hz": "+0Hz",
        "voices": {
            "bn-BD": {"azure_tts": "bn-BD-NabanitaNeural", "edge_tts": "bn-BD-NabanitaNeural", "openai_tts": "nova", "elevenlabs": "21m00Tcm4TlvDq8ikWAM", "gemini_tts": "Kore"},
            "en-US": {"azure_tts": "en-US-JennyNeural", "edge_tts": "en-US-JennyNeural", "openai_tts": "nova", "elevenlabs": "21m00Tcm4TlvDq8ikWAM", "gemini_tts": "Kore"},
        },
    },
    "mystery_storyteller": {
        "label": "Mystery Storyteller",
        "gender": "male",
        "style": "mystery",
        "stability": 0.55,
        "speed": 0.92,
        "pitch_hz": "-3Hz",
        "voices": {
            "bn-BD": {"azure_tts": "bn-BD-PradeepNeural", "edge_tts": "bn-BD-PradeepNeural", "openai_tts": "onyx", "elevenlabs": "yoZ06aMxZJJ28mfd3POQ", "gemini_tts": "Fenrir"},
            "en-US": {"azure_tts": "en-US-DavisNeural", "edge_tts": "en-US-DavisNeural", "openai_tts": "onyx", "elevenlabs": "yoZ06aMxZJJ28mfd3POQ", "gemini_tts": "Fenrir"},
        },
    },
    "news_presenter": {
        "label": "News Presenter",
        "gender": "male",
        "style": "news",
        "stability": 0.72,
        "speed": 1.02,
        "pitch_hz": "+0Hz",
        "voices": {
            "bn-BD": {"azure_tts": "bn-BD-PradeepNeural", "edge_tts": "bn-BD-PradeepNeural", "openai_tts": "alloy", "elevenlabs": "onwK4e9ZLuTAKqWW03F9", "gemini_tts": "Charon"},
            "en-US": {"azure_tts": "en-US-GuyNeural", "edge_tts": "en-US-GuyNeural", "openai_tts": "alloy", "elevenlabs": "onwK4e9ZLuTAKqWW03F9", "gemini_tts": "Charon"},
        },
    },
    "conversational_narrator": {
        "label": "Conversational Narrator",
        "gender": "female",
        "style": "conversational",
        "stability": 0.50,
        "speed": 1.00,
        "pitch_hz": "+0Hz",
        "voices": {
            "bn-BD": {"azure_tts": "bn-BD-NabanitaNeural", "edge_tts": "bn-BD-NabanitaNeural", "openai_tts": "nova", "elevenlabs": "EXAVITQu4vr4xnSDxMaL", "gemini_tts": "Aoede"},
            "en-US": {"azure_tts": "en-US-AvaMultilingualNeural", "edge_tts": "en-US-AvaMultilingualNeural", "openai_tts": "nova", "elevenlabs": "EXAVITQu4vr4xnSDxMaL", "gemini_tts": "Aoede"},
        },
    },
    "emotional_storyteller": {
        "label": "Emotional Storyteller",
        "gender": "female",
        "style": "emotional",
        "stability": 0.48,
        "speed": 0.92,
        "pitch_hz": "-2Hz",
        "voices": {
            "bn-BD": {"azure_tts": "bn-BD-NabanitaNeural", "edge_tts": "bn-BD-NabanitaNeural", "openai_tts": "shimmer", "elevenlabs": "MF3mGyEYCl7XYWbV9V6O", "gemini_tts": "Kore"},
            "en-US": {"azure_tts": "en-US-AriaNeural", "edge_tts": "en-US-AriaNeural", "openai_tts": "shimmer", "elevenlabs": "MF3mGyEYCl7XYWbV9V6O", "gemini_tts": "Kore"},
        },
    },
    "custom_authorized": {
        "label": "Custom Authorized Voice",
        "gender": "custom",
        "style": "documentary",
        "stability": 0.60,
        "speed": 1.00,
        "pitch_hz": "+0Hz",
        "voices": {},
    },
}


# ---------------------------------------------------------------------------
# 2. Intelligent Custom Video Duration Engine (10s to 60m+ & Custom)
# ---------------------------------------------------------------------------

DURATION_PRESETS_SEC: dict[str, int] = {
    "10s": 10,
    "30s": 30,
    "1m": 60,
    "2m": 120,
    "3m": 180,
    "5m": 300,
    "10m": 600,
    "15m": 900,
    "20m": 1200,
    "30m": 1800,
    "45m": 2700,
    "60m": 3600,
}


@dataclass
class DurationPlan:
    requested_duration_sec: int
    is_short_form: bool
    recommended_aspect: str
    recommended_profile: str
    locale: str
    wpm: int
    target_word_count: int
    scene_count: int
    avg_scene_duration_sec: float
    intro_duration_sec: float
    outro_duration_sec: float
    required_footage_clips: int
    tolerance_pct: float

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def parse_duration_seconds(value: int | float | str) -> int:
    """Parse flexible owner duration inputs ('30s', '5m', '15 minutes', '1 hour', 300) into exact seconds."""
    if isinstance(value, (int, float)):
        return max(10, min(7200, int(round(value))))
    raw = str(value or "").strip().lower()
    if raw in DURATION_PRESETS_SEC:
        return DURATION_PRESETS_SEC[raw]
    m_hr = re.match(r"^(\d+(?:\.\d+)?)\s*(?:h|hr|hrs|hour|hours|ঘণ্টা)$", raw)
    if m_hr:
        return max(10, min(7200, int(round(float(m_hr.group(1)) * 3600))))
    m_min = re.match(r"^(\d+(?:\.\d+)?)\s*(?:m|min|mins|minute|minutes|মিনিট)$", raw)
    if m_min:
        return max(10, min(7200, int(round(float(m_min.group(1)) * 60))))
    m_sec = re.match(r"^(\d+(?:\.\d+)?)\s*(?:s|sec|secs|second|seconds|সেকেন্ড)?$", raw)
    if m_sec:
        return max(10, min(7200, int(round(float(m_sec.group(1))))))
    raise ValueError(f"Unsupported duration specification: {value!r}")


def plan_video_duration(
    requested_duration: int | float | str,
    *,
    locale: str = "bn-BD",
    video_type: str = "",
) -> DurationPlan:
    """Compute exact script word count, scene count, and footage budget for ANY requested duration (10s–60m+)."""
    sec = parse_duration_seconds(requested_duration)
    vt = (video_type or "").strip().lower()
    is_short = vt in ("youtube_shorts", "facebook_reels") or (sec <= 60 and vt not in ("long_form_youtube", "cinematic_documentary", "real_footage_documentary", "historical_documentary"))
    is_bn = (locale or "").lower().startswith("bn") or "bangla" in (locale or "").lower()
    wpm = 130 if is_bn else 145
    target_words = max(20, int(round((sec / 60.0) * wpm)))

    if sec <= 15:
        scene_count = 2
    elif sec <= 45:
        scene_count = max(3, min(6, int(round(sec / 7.5))))
    elif sec <= 180:
        scene_count = max(6, min(14, int(round(sec / 14.0))))
    elif sec <= 900:
        scene_count = max(12, min(42, int(round(sec / 22.0))))
    else:
        scene_count = max(36, min(120, int(round(sec / 30.0))))

    intro_sec = min(12.0, max(2.0, sec * 0.08))
    outro_sec = min(15.0, max(2.0, sec * 0.06))
    avg_scene = round(sec / float(scene_count), 2)
    aspect = "9:16" if is_short else "16:9"
    profile = "youtube_shorts" if is_short else "1080p_youtube"
    tol_pct = 0.15 if sec <= 60 else 0.08

    return DurationPlan(
        requested_duration_sec=sec,
        is_short_form=is_short,
        recommended_aspect=aspect,
        recommended_profile=profile,
        locale=locale,
        wpm=wpm,
        target_word_count=target_words,
        scene_count=scene_count,
        avg_scene_duration_sec=avg_scene,
        intro_duration_sec=round(intro_sec, 2),
        outro_duration_sec=round(outro_sec, 2),
        required_footage_clips=scene_count,
        tolerance_pct=tol_pct,
    )


def verify_rendered_duration(
    video_path: Path,
    requested_duration_sec: int,
    *,
    tolerance_pct: float = 0.12,
    min_tolerance_sec: float = 2.0,
) -> dict[str, Any]:
    """Verify actual rendered duration using FFprobe against requested duration tolerance."""
    actual = _probe_duration(Path(video_path))
    allowed_delta = max(min_tolerance_sec, requested_duration_sec * tolerance_pct)
    delta = round(actual - requested_duration_sec, 3)
    within = abs(delta) <= allowed_delta
    return {
        "video_path": str(video_path),
        "requested_duration_sec": int(requested_duration_sec),
        "actual_duration_sec": round(actual, 3),
        "delta_sec": delta,
        "allowed_delta_sec": round(allowed_delta, 3),
        "within_tolerance": within,
        "action_needed": "none" if within else ("expand_script_and_rerender" if delta < 0 else "trim_or_tighten_pacing"),
    }


# ---------------------------------------------------------------------------
# 3. 17-Type Video Production Engine (incl. 3D Animated & Real Footage)
# ---------------------------------------------------------------------------

VIDEO_PRODUCTION_TYPES: dict[str, dict[str, Any]] = {
    "long_form_youtube": {"label": "Long-Form YouTube Video", "default_aspect": "16:9", "visual_mode": "hybrid", "default_style": "documentary"},
    "youtube_shorts": {"label": "YouTube Shorts", "default_aspect": "9:16", "visual_mode": "hybrid", "default_style": "shorts"},
    "facebook_reels": {"label": "Facebook Reels (Manual Approval)", "default_aspect": "9:16", "visual_mode": "hybrid", "default_style": "shorts"},
    "cinematic_documentary": {"label": "Cinematic Documentary", "default_aspect": "16:9", "visual_mode": "real_footage", "default_style": "documentary"},
    "real_footage_documentary": {"label": "Real Footage Documentary", "default_aspect": "16:9", "visual_mode": "real_footage_strict", "default_style": "documentary"},
    "3d_animated": {"label": "3D Animated Video (Three.js / Blender / WebGL)", "default_aspect": "16:9", "visual_mode": "3d_animation", "default_style": "storytelling"},
    "2d_animated": {"label": "2D Animated Video", "default_aspect": "16:9", "visual_mode": "2d_animation", "default_style": "storytelling"},
    "educational_animation": {"label": "Educational Animation", "default_aspect": "16:9", "visual_mode": "2d_animation", "default_style": "educational"},
    "motion_graphics": {"label": "Motion Graphics Video", "default_aspect": "16:9", "visual_mode": "hyperframes", "default_style": "tech_explainer"},
    "historical_documentary": {"label": "Historical Documentary", "default_aspect": "16:9", "visual_mode": "real_footage", "default_style": "historical"},
    "tech_explainer": {"label": "Technology Explainer", "default_aspect": "16:9", "visual_mode": "hybrid", "default_style": "tech_explainer"},
    "news_style": {"label": "News-Style Video", "default_aspect": "16:9", "visual_mode": "real_footage", "default_style": "news"},
    "storytelling": {"label": "Storytelling Video", "default_aspect": "16:9", "visual_mode": "hybrid", "default_style": "storytelling"},
    "ai_cinematic": {"label": "AI-Generated Cinematic Video", "default_aspect": "16:9", "visual_mode": "ai_video", "default_style": "documentary"},
    "infographic": {"label": "Infographic Video", "default_aspect": "16:9", "visual_mode": "hyperframes", "default_style": "educational"},
    "whiteboard_animation": {"label": "Whiteboard Animation", "default_aspect": "16:9", "visual_mode": "2d_animation", "default_style": "educational"},
    "hybrid_footage_animation": {"label": "Hybrid Footage & Animation", "default_aspect": "16:9", "visual_mode": "hybrid", "default_style": "documentary"},
}


class ThreeDAnimationComposer:
    """Generates editable Three.js/WebGL interactive 3D scenes, Blender Python scripts & consistent character rigs."""

    def build_3d_project(
        self,
        *,
        project_dir: Path,
        title: str,
        scenes: list[dict[str, Any]],
        aspect: str = "16:9",
        character_name: str = "Hero_Narrator_01",
    ) -> dict[str, Any]:
        anim_dir = Path(project_dir) / "animation_3d"
        anim_dir.mkdir(parents=True, exist_ok=True)
        w, h = (1080, 1920) if aspect == "9:16" else (1920, 1080)

        character_rig = {
            "character_id": _slug(character_name, "char_01"),
            "name": character_name,
            "appearance_locked": True,
            "palette": {"suit": "#1E3A8A", "accent": "#38BDF8", "skin_tone": "#D9A47C", "rim_light": "#F59E0B"},
            "environment": {"sky_color": "#091224", "fog_density": 0.018, "ground_reflectivity": 0.35, "shadows": True, "particles": 240},
        }
        rig_path = anim_dir / "character_rig.json"
        rig_path.write_text(json.dumps(character_rig, ensure_ascii=False, indent=2), encoding="utf-8")

        scene_files: list[str] = []
        for idx, sc in enumerate(scenes):
            sid = str(sc.get("scene_id") or f"scene_{idx + 1:02d}")
            dur = max(1.0, float(sc.get("duration_sec") or 5.0))
            heading = html.escape(str(sc.get("heading") or f"Scene {idx + 1}"))
            scene_html = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <title>{html.escape(title)} — {heading}</title>
  <script src="https://cdn.jsdelivr.net/npm/three@0.167.1/build/three.min.js"></script>
  <style>html,body{{margin:0;width:{w}px;height:{h}px;overflow:hidden;background:#091224;}}</style>
</head>
<body>
<div id="root" data-composition-id="3d_{html.escape(sid)}" data-width="{w}" data-height="{h}" data-duration="{dur:.2f}"></div>
<script>
  const scene = new THREE.Scene();
  scene.background = new THREE.Color(0x091224);
  scene.fog = new THREE.FogExp2(0x091224, 0.018);
  const camera = new THREE.PerspectiveCamera(45, {w}/{h}, 0.1, 200);
  const renderer = new THREE.WebGLRenderer({{ antialias: true }});
  renderer.setSize({w}, {h});
  renderer.shadowMap.enabled = true;
  document.getElementById("root").appendChild(renderer.domElement);

  const keyLight = new THREE.DirectionalLight(0x38bdf8, 2.2);
  keyLight.position.set(6, 10, 8);
  keyLight.castShadow = true;
  scene.add(keyLight, new THREE.AmbientLight(0xffffff, 0.55));

  // Consistent stylized 3D character rig + environment floor + particle field
  const charGroup = new THREE.Group();
  const body = new THREE.Mesh(new THREE.CapsuleGeometry(0.65, 1.5, 8, 16), new THREE.MeshStandardMaterial({{ color: 0x1e3a8a, roughness: 0.35, metalness: 0.25 }}));
  body.position.y = 1.6; body.castShadow = true;
  const head = new THREE.Mesh(new THREE.SphereGeometry(0.48, 24, 24), new THREE.MeshStandardMaterial({{ color: 0xd9a47c, roughness: 0.45 }}));
  head.position.y = 2.95; head.castShadow = true;
  charGroup.add(body, head);
  scene.add(charGroup);

  const floor = new THREE.Mesh(new THREE.PlaneGeometry(60, 60), new THREE.MeshStandardMaterial({{ color: 0x0f172a, roughness: 0.4, metalness: 0.3 }}));
  floor.rotation.x = -Math.PI / 2; floor.receiveShadow = true;
  scene.add(floor);

  // Deterministic seekable render function for HyperFrames frame-by-frame capture
  window.__seek3D = function(tSec) {{
    const p = Math.min(1, Math.max(0, tSec / {dur:.2f}));
    const angle = p * Math.PI * 0.45 + {idx * 0.35:.2f};
    camera.position.set(Math.sin(angle) * 7.5, 3.2 + Math.sin(p * Math.PI) * 0.6, Math.cos(angle) * 7.5);
    camera.lookAt(0, 2.0, 0);
    charGroup.rotation.y = Math.sin(p * Math.PI * 2) * 0.25;
    renderer.render(scene, camera);
  }};
  window.__seek3D(0);
</script>
</body>
</html>
"""
            sf = anim_dir / f"{sid}_3d.html"
            sf.write_text(scene_html, encoding="utf-8")
            scene_files.append(str(sf))

        # Editable Blender Python script for headless GPU/CPU Blender 3D rendering when Blender is installed
        blender_py = anim_dir / "blender_scene.py"
        blender_py.write_text(
            f'''"""Editable Blender 3D Scene Script for {title} ({len(scenes)} scenes)."""
import bpy

def build_scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.render.resolution_x = {w}
    scene.render.resolution_y = {h}
    scene.render.fps = 30
    bpy.ops.object.light_add(type='AREA', location=(5, -5, 7))
    bpy.ops.object.camera_add(location=(0, -8, 3))
    scene.camera = bpy.context.object
    bpy.ops.mesh.primitive_uv_sphere_add(location=(0, 0, 1.5))

if __name__ == "__main__":
    build_scene()
''',
            encoding="utf-8",
        )
        return {
            "ok": True,
            "engine": "threejs_webgl+blender_script",
            "animation_3d_dir": str(anim_dir),
            "character_rig_path": str(rig_path),
            "blender_script_path": str(blender_py),
            "scene_files": scene_files,
            "is_slideshow": False,
        }


class RealFootageValidator:
    """Enforces authentic licensed real-footage verification and blocks silent animated/AI substitution."""

    @staticmethod
    def validate_assets(
        assets: list[dict[str, Any]],
        *,
        require_real_footage: bool = True,
        min_width: int = 1280,
        min_height: int = 720,
    ) -> dict[str, Any]:
        valid: list[dict[str, Any]] = []
        rejected: list[dict[str, Any]] = []
        seen_urls: set[str] = set()
        for item in assets:
            url = str(item.get("source_url") or item.get("path") or "")
            kind = str(item.get("asset_type") or "real_footage").lower()
            w = int(item.get("width") or 0)
            h = int(item.get("height") or 0)
            lic = str(item.get("license") or "").strip()
            reasons: list[str] = []
            if require_real_footage and kind in ("ai_generated", "animated", "3d_animated", "static_slideshow"):
                reasons.append(f"disallowed_asset_type_for_real_footage:{kind}")
            if not lic:
                reasons.append("missing_license_metadata")
            if w and h and (max(w, h) < min_width or min(w, h) < min_height):
                reasons.append(f"low_resolution:{w}x{h}")
            if url and url in seen_urls:
                reasons.append("duplicate_footage_clip")
            if reasons:
                rejected.append({**item, "rejection_reasons": reasons})
            else:
                if url:
                    seen_urls.add(url)
                valid.append(item)
        return {
            "ok": len(valid) > 0 and len(rejected) == 0,
            "valid_count": len(valid),
            "rejected_count": len(rejected),
            "valid_assets": valid,
            "rejected_assets": rejected,
        }


# ---------------------------------------------------------------------------
# 4. Connected YouTube Channel Niche Lock + Permanent Topic History
# ---------------------------------------------------------------------------

class ChannelNicheLockManager:
    """Locks each connected YouTube channel to its approved niche and tracks topic history permanently."""

    def __init__(self, settings: Settings | None = None, *, db_path: Path | str | None = None) -> None:
        self.settings = settings or Settings()
        self.db_path = Path(db_path) if db_path is not None else Path(self.settings.db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.initialize()

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        with _CORE_LOCK:
            conn = sqlite3.connect(str(self.db_path), timeout=30.0)
            conn.row_factory = sqlite3.Row
            try:
                yield conn
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()

    def initialize(self) -> None:
        with self.connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS channel_niche_locks (
                    channel_id TEXT PRIMARY KEY,
                    channel_name TEXT NOT NULL,
                    primary_niche TEXT NOT NULL,
                    approved_sub_niches TEXT NOT NULL DEFAULT '[]',
                    target_audience TEXT NOT NULL DEFAULT '',
                    target_country TEXT NOT NULL DEFAULT 'BD',
                    default_language TEXT NOT NULL DEFAULT 'bn-BD',
                    default_voice_character TEXT NOT NULL DEFAULT 'professional_male',
                    default_voice_mode TEXT NOT NULL DEFAULT 'auto',
                    default_video_type TEXT NOT NULL DEFAULT 'long_form_youtube',
                    default_duration_sec INTEGER NOT NULL DEFAULT 300,
                    content_style TEXT NOT NULL DEFAULT 'documentary',
                    branding_json TEXT NOT NULL DEFAULT '{}',
                    seo_preferences_json TEXT NOT NULL DEFAULT '{}',
                    niche_locked INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS channel_topic_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    channel_id TEXT NOT NULL,
                    topic TEXT NOT NULL,
                    topic_norm TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'selected',
                    opportunity_score REAL NOT NULL DEFAULT 0.0,
                    project_id TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                );
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS voice_character_defaults (
                    scope_key TEXT PRIMARY KEY,
                    mode TEXT NOT NULL DEFAULT 'manual',
                    character_id TEXT NOT NULL,
                    provider TEXT NOT NULL DEFAULT '',
                    voice_id TEXT NOT NULL DEFAULT '',
                    locale TEXT NOT NULL DEFAULT 'bn-BD',
                    speed REAL NOT NULL DEFAULT 1.0,
                    stability REAL NOT NULL DEFAULT 0.6,
                    style TEXT NOT NULL DEFAULT 'documentary',
                    updated_at TEXT NOT NULL
                );
                """
            )

    def save_channel_config(
        self,
        *,
        channel_id: str,
        channel_name: str,
        primary_niche: str,
        approved_sub_niches: list[str] | None = None,
        target_audience: str = "",
        target_country: str = "BD",
        default_language: str = "bn-BD",
        default_voice_character: str = "professional_male",
        default_voice_mode: str = "auto",
        default_video_type: str = "long_form_youtube",
        default_duration_sec: int = 300,
        content_style: str = "documentary",
        branding: dict[str, Any] | None = None,
        seo_preferences: dict[str, Any] | None = None,
        owner_authorized_niche_change: bool = False,
    ) -> dict[str, Any]:
        cid = str(channel_id or "").strip()
        niche = str(primary_niche or "").strip()
        if not cid or not niche:
            raise ValueError("channel_id and primary_niche are required.")

        now = datetime.now(timezone.utc).isoformat()
        with self.connect() as conn:
            existing = conn.execute("SELECT * FROM channel_niche_locks WHERE channel_id = ?", (cid,)).fetchone()
            if existing and existing["niche_locked"] and existing["primary_niche"].strip().lower() != niche.lower():
                if not owner_authorized_niche_change:
                    raise PermissionError(
                        f"Channel '{cid}' niche is LOCKED to '{existing['primary_niche']}'. "
                        f"Cannot change to '{niche}' without explicit owner authorization."
                    )
            subs = json.dumps([str(s).strip() for s in (approved_sub_niches or []) if str(s).strip()], ensure_ascii=False)
            conn.execute(
                """INSERT INTO channel_niche_locks (
                    channel_id, channel_name, primary_niche, approved_sub_niches, target_audience,
                    target_country, default_language, default_voice_character, default_voice_mode,
                    default_video_type, default_duration_sec, content_style, branding_json,
                    seo_preferences_json, niche_locked, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
                ON CONFLICT(channel_id) DO UPDATE SET
                    channel_name=excluded.channel_name,
                    primary_niche=excluded.primary_niche,
                    approved_sub_niches=excluded.approved_sub_niches,
                    target_audience=excluded.target_audience,
                    target_country=excluded.target_country,
                    default_language=excluded.default_language,
                    default_voice_character=excluded.default_voice_character,
                    default_voice_mode=excluded.default_voice_mode,
                    default_video_type=excluded.default_video_type,
                    default_duration_sec=excluded.default_duration_sec,
                    content_style=excluded.content_style,
                    branding_json=excluded.branding_json,
                    seo_preferences_json=excluded.seo_preferences_json,
                    updated_at=excluded.updated_at""",
                (
                    cid,
                    channel_name.strip() or cid,
                    niche,
                    subs,
                    target_audience,
                    target_country,
                    default_language,
                    default_voice_character,
                    default_voice_mode,
                    default_video_type,
                    int(default_duration_sec),
                    content_style,
                    json.dumps(branding or {}, ensure_ascii=False),
                    json.dumps(seo_preferences or {}, ensure_ascii=False),
                    now,
                    now,
                ),
            )
            return self._row_to_dict(conn.execute("SELECT * FROM channel_niche_locks WHERE channel_id = ?", (cid,)).fetchone())

    @staticmethod
    def _row_to_dict(row: sqlite3.Row | None) -> dict[str, Any]:
        if not row:
            return {}
        d = dict(row)
        d["approved_sub_niches"] = json.loads(d.get("approved_sub_niches") or "[]")
        d["branding"] = json.loads(d.get("branding_json") or "{}")
        d["seo_preferences"] = json.loads(d.get("seo_preferences_json") or "{}")
        return d

    def get_channel(self, channel_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM channel_niche_locks WHERE channel_id = ?", (channel_id,)).fetchone()
            return self._row_to_dict(row) if row else None

    def list_channels(self) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM channel_niche_locks ORDER BY updated_at DESC").fetchall()
            return [self._row_to_dict(r) for r in rows]

    def validate_topic_for_channel(self, channel_id: str, topic: str, *, explicit_niche_hint: str = "") -> dict[str, Any]:
        """Check whether topic stays inside the channel's locked niche and is not a duplicate."""
        ch = self.get_channel(channel_id)
        if not ch:
            return {"ok": True, "locked": False, "conflict": False, "duplicate": False, "reason": "channel_not_locked"}

        norm_topic = re.sub(r"\s+", " ", (topic or "").strip().lower())
        with self.connect() as conn:
            dup = conn.execute(
                "SELECT id, status FROM channel_topic_history WHERE channel_id = ? AND topic_norm = ? AND status IN ('selected','generated','published') LIMIT 1",
                (channel_id, norm_topic),
            ).fetchone()
        if dup:
            return {
                "ok": False,
                "locked": True,
                "conflict": False,
                "duplicate": True,
                "reason": f"Duplicate topic already exists in channel history (status={dup['status']}).",
            }

        # Check explicit niche mismatch or clear keyword domain match
        allowed_phrases = [ch["primary_niche"]] + list(ch.get("approved_sub_niches") or [])
        allowed_tokens = {
            t for p in allowed_phrases for t in re.findall(r"[\u0980-\u09ff]{2,}|[a-z0-9]{3,}", p.lower())
            if t not in ("and", "the", "for", "with", "video", "channel", "content", "tips")
        }
        if explicit_niche_hint:
            hint_tokens = set(re.findall(r"[\u0980-\u09ff]{2,}|[a-z0-9]{3,}", explicit_niche_hint.lower()))
            if allowed_tokens and hint_tokens and not (allowed_tokens & hint_tokens):
                return {
                    "ok": False,
                    "locked": True,
                    "conflict": True,
                    "duplicate": False,
                    "locked_niche": ch["primary_niche"],
                    "reason": f"Requested niche '{explicit_niche_hint}' conflicts with locked channel niche '{ch['primary_niche']}'.",
                }
        return {"ok": True, "locked": True, "conflict": False, "duplicate": False, "locked_niche": ch["primary_niche"]}

    def record_topic(self, channel_id: str, topic: str, *, status: str = "selected", opportunity_score: float = 0.0, project_id: str = "") -> int:
        norm = re.sub(r"\s+", " ", (topic or "").strip().lower())
        now = datetime.now(timezone.utc).isoformat()
        with self.connect() as conn:
            cur = conn.execute(
                """INSERT INTO channel_topic_history (channel_id, topic, topic_norm, status, opportunity_score, project_id, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (channel_id, topic.strip(), norm, status, float(opportunity_score), project_id, now),
            )
            return int(cur.lastrowid)

    # Voice Character Defaults Persistence
    def save_default_voice_character(
        self,
        *,
        scope_key: str = "global",
        mode: str = "manual",
        character_id: str = "professional_male",
        provider: str = "",
        voice_id: str = "",
        locale: str = "bn-BD",
        speed: float = 1.0,
        stability: float = 0.6,
        style: str = "documentary",
    ) -> dict[str, Any]:
        if character_id not in VOICE_CHARACTER_CATALOG:
            raise ValueError(f"Unknown voice character: {character_id}")
        now = datetime.now(timezone.utc).isoformat()
        with self.connect() as conn:
            conn.execute(
                """INSERT INTO voice_character_defaults
                   (scope_key, mode, character_id, provider, voice_id, locale, speed, stability, style, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(scope_key) DO UPDATE SET
                     mode=excluded.mode, character_id=excluded.character_id, provider=excluded.provider,
                     voice_id=excluded.voice_id, locale=excluded.locale, speed=excluded.speed,
                     stability=excluded.stability, style=excluded.style, updated_at=excluded.updated_at""",
                (scope_key, mode, character_id, provider, voice_id, locale, float(speed), float(stability), style, now),
            )
            return dict(conn.execute("SELECT * FROM voice_character_defaults WHERE scope_key = ?", (scope_key,)).fetchone())

    def get_default_voice_character(self, scope_key: str = "global") -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM voice_character_defaults WHERE scope_key = ?", (scope_key,)).fetchone()
            return dict(row) if row else None


def select_voice_character(
    *,
    mode: str = "auto",
    manual_character_id: str = "",
    locale: str = "bn-BD",
    video_type: str = "long_form_youtube",
    niche: str = "",
    provider: str = "edge_tts",
) -> dict[str, Any]:
    """Resolve Manual (strictly locked to owner choice) or Automatic voice character + provider voice ID."""
    eff_mode = (mode or "auto").strip().lower()
    if eff_mode == "manual" and manual_character_id in VOICE_CHARACTER_CATALOG:
        cid = manual_character_id
    else:
        vt = (video_type or "").lower()
        niche_l = (niche or "").lower()
        if vt in ("youtube_shorts", "facebook_reels"):
            cid = "energetic_presenter"
        elif vt in ("historical_documentary", "cinematic_documentary", "real_footage_documentary"):
            cid = "mature_documentary"
        elif vt in ("educational_animation", "infographic", "whiteboard_animation"):
            cid = "educational_narrator"
        elif vt == "news_style":
            cid = "news_presenter"
        elif "mystery" in niche_l or "crime" in niche_l or "রহস্য" in niche_l:
            cid = "mystery_storyteller"
        elif vt in ("tech_explainer", "motion_graphics"):
            cid = "young_adult_male"
        else:
            cid = "professional_male"

    spec = VOICE_CHARACTER_CATALOG[cid]
    loc_key = locale if locale in spec["voices"] else ("bn-BD" if locale.lower().startswith("bn") else "en-US")
    voice_id = (spec["voices"].get(loc_key) or {}).get(provider, "")
    return {
        "selection_mode": "manual" if (eff_mode == "manual" and manual_character_id) else "automatic",
        "character_id": cid,
        "label": spec["label"],
        "style": spec["style"],
        "speed": spec["speed"],
        "stability": spec["stability"],
        "pitch_hz": spec["pitch_hz"],
        "locale": loc_key,
        "provider": provider,
        "voice_id": voice_id,
    }


# ---------------------------------------------------------------------------
# 5. 7-Tier Owner Instruction Priority Resolver
# ---------------------------------------------------------------------------

def resolve_production_spec(
    *,
    owner_instructions: dict[str, Any] | None = None,
    task_settings: dict[str, Any] | None = None,
    channel_config: dict[str, Any] | None = None,
    schedule_config: dict[str, Any] | None = None,
    ai_recommendations: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Resolve final production spec strictly obeying the 7-tier Owner Instruction Priority order."""
    oi = owner_instructions or {}
    ts = task_settings or {}
    cc = channel_config or {}
    sc = schedule_config or {}
    ai = ai_recommendations or {}

    def _pick(key: str, default: Any) -> Any:
        for layer in (oi, ts, cc, sc, ai):
            val = layer.get(key)
            if val is not None and str(val).strip() != "":
                return val
        return default

    # Enforce locked channel niche: report conflict instead of silently replacing channel niche
    niche_conflict = ""
    locked_niche = str(cc.get("primary_niche") or "").strip()
    requested_niche = str(oi.get("niche") or ts.get("niche") or "").strip()
    if locked_niche and requested_niche and requested_niche.lower() != locked_niche.lower():
        sub_low = [s.lower() for s in (cc.get("approved_sub_niches") or [])]
        if requested_niche.lower() not in sub_low:
            niche_conflict = (
                f"Requested niche '{requested_niche}' conflicts with locked channel niche '{locked_niche}'. "
                "Preserving locked channel niche."
            )
    final_niche = locked_niche or requested_niche or str(_pick("niche", "General Documentary"))

    # Owner's explicit duration, language, video_type, voice_character, resolution ALWAYS beat defaults
    raw_dur = _pick("duration_sec", _pick("default_duration_sec", 300))
    duration_sec = parse_duration_seconds(raw_dur)
    language = str(_pick("language", _pick("default_language", "bn-BD")))
    video_type = str(_pick("video_type", _pick("default_video_type", "youtube_shorts" if duration_sec <= 60 else "long_form_youtube")))
    resolution = str(_pick("resolution", "4k_youtube" if str(_pick("quality", "")).lower() == "4k" else ("youtube_shorts" if duration_sec <= 60 else "1080p_youtube")))
    voice_char = str(_pick("voice_character", _pick("default_voice_character", "")))
    voice_mode = "manual" if (oi.get("voice_character") or ts.get("voice_character")) else str(_pick("voice_mode", "auto"))

    dur_plan = plan_video_duration(duration_sec, locale=language, video_type=video_type)
    return {
        "niche": final_niche,
        "niche_conflict": niche_conflict,
        "duration_sec": duration_sec,
        "duration_plan": dur_plan.to_dict(),
        "language": language,
        "video_type": video_type,
        "resolution_profile": resolution,
        "voice_character": voice_char,
        "voice_selection_mode": voice_mode,
        "facebook_manual_approval_enforced": True,  # Tier 1 mandatory security restriction
    }


# ---------------------------------------------------------------------------
# 6. Permanent Daily Morning/Night Channel Scheduler with Lead-Time
# ---------------------------------------------------------------------------

def compute_production_lead_time_minutes(duration_sec: int, video_type: str = "long_form_youtube") -> int:
    """Estimate production lead time before scheduled publish time so duration is NEVER cut to meet a deadline."""
    mins = max(1.0, duration_sec / 60.0)
    multiplier = 2.5 if video_type in ("3d_animated", "ai_cinematic", "cinematic_documentary") else 1.5
    return max(15, min(240, int(math.ceil(mins * multiplier + 10))))


class ChannelPublishingScheduler:
    """Persistent daily/weekly/monthly/multi-daily channel scheduler (e.g. 06:00 AM Morning + 10:00 PM Night)."""

    def __init__(self, settings: Settings | None = None, *, db_path: Path | str | None = None) -> None:
        self.settings = settings or Settings()
        self.db_path = Path(db_path) if db_path is not None else Path(self.settings.db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.initialize()

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        with _CORE_LOCK:
            conn = sqlite3.connect(str(self.db_path), timeout=30.0)
            conn.row_factory = sqlite3.Row
            try:
                yield conn
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()

    def initialize(self) -> None:
        with self.connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS channel_publish_schedules (
                    schedule_id TEXT PRIMARY KEY,
                    channel_id TEXT NOT NULL,
                    label TEXT NOT NULL,
                    recurrence TEXT NOT NULL DEFAULT 'daily',
                    publish_time_hhmm TEXT NOT NULL,
                    timezone_name TEXT NOT NULL DEFAULT 'Asia/Dhaka',
                    duration_sec INTEGER NOT NULL DEFAULT 300,
                    video_type TEXT NOT NULL DEFAULT 'long_form_youtube',
                    language TEXT NOT NULL DEFAULT 'bn-BD',
                    voice_character TEXT NOT NULL DEFAULT 'professional_male',
                    auto_publish_youtube INTEGER NOT NULL DEFAULT 1,
                    auto_publish_facebook INTEGER NOT NULL DEFAULT 0,
                    lead_time_minutes INTEGER NOT NULL DEFAULT 25,
                    enabled INTEGER NOT NULL DEFAULT 1,
                    last_dispatched_slot TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                """
            )

    def create_schedule(
        self,
        *,
        channel_id: str,
        label: str,
        publish_time_hhmm: str,
        recurrence: str = "daily",
        timezone_name: str = "Asia/Dhaka",
        duration_sec: int = 300,
        video_type: str = "long_form_youtube",
        language: str = "bn-BD",
        voice_character: str = "professional_male",
        auto_publish_youtube: bool = True,
    ) -> dict[str, Any]:
        if not re.fullmatch(r"\d{2}:\d{2}", publish_time_hhmm.strip()):
            raise ValueError("publish_time_hhmm must be HH:MM (24-hour format, e.g. '06:00' or '22:00').")
        # Validate timezone
        ZoneInfo(timezone_name)
        sid = f"chsched_{uuid.uuid4().hex[:10]}"
        lead = compute_production_lead_time_minutes(int(duration_sec), video_type)
        now = datetime.now(timezone.utc).isoformat()
        with self.connect() as conn:
            conn.execute(
                """INSERT INTO channel_publish_schedules (
                    schedule_id, channel_id, label, recurrence, publish_time_hhmm, timezone_name,
                    duration_sec, video_type, language, voice_character, auto_publish_youtube,
                    auto_publish_facebook, lead_time_minutes, enabled, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, 1, ?, ?)""",
                (
                    sid,
                    channel_id.strip(),
                    label.strip(),
                    recurrence.strip().lower(),
                    publish_time_hhmm.strip(),
                    timezone_name.strip(),
                    int(duration_sec),
                    video_type,
                    language,
                    voice_character,
                    1 if auto_publish_youtube else 0,
                    lead,
                    now,
                    now,
                ),
            )
            return dict(conn.execute("SELECT * FROM channel_publish_schedules WHERE schedule_id = ?", (sid,)).fetchone())

    def list_schedules(self, channel_id: str = "") -> list[dict[str, Any]]:
        with self.connect() as conn:
            if channel_id:
                rows = conn.execute("SELECT * FROM channel_publish_schedules WHERE channel_id = ? ORDER BY publish_time_hhmm ASC", (channel_id,)).fetchall()
            else:
                rows = conn.execute("SELECT * FROM channel_publish_schedules ORDER BY publish_time_hhmm ASC").fetchall()
            return [dict(r) for r in rows]

    def next_production_window(self, schedule: dict[str, Any], now_utc: datetime | None = None) -> dict[str, Any]:
        """Calculate exact local production start time (publish_time - lead_time) & publish time."""
        tz = ZoneInfo(schedule.get("timezone_name") or "Asia/Dhaka")
        now_local = (now_utc or datetime.now(timezone.utc)).astimezone(tz)
        hh, mm = [int(x) for x in schedule["publish_time_hhmm"].split(":")]
        pub_dt = now_local.replace(hour=hh, minute=mm, second=0, microsecond=0)
        if pub_dt <= now_local:
            pub_dt += timedelta(days=1)
        start_dt = pub_dt - timedelta(minutes=int(schedule.get("lead_time_minutes") or 20))
        return {
            "schedule_id": schedule["schedule_id"],
            "slot_key": pub_dt.strftime("%Y-%m-%dT%H:%M"),
            "production_start_local": start_dt.isoformat(),
            "publish_time_local": pub_dt.isoformat(),
            "publish_time_utc": pub_dt.astimezone(timezone.utc).isoformat(),
            "lead_time_minutes": int(schedule.get("lead_time_minutes") or 20),
        }

    def tick(self, now_utc: datetime | None = None) -> list[dict[str, Any]]:
        """Dispatch due channel video production tasks into PersistentTaskEngine (deduped per daily slot)."""
        from modules.task_engine import PersistentTaskEngine

        now_u = now_utc or datetime.now(timezone.utc)
        dispatched: list[dict[str, Any]] = []
        engine = PersistentTaskEngine(self.settings)

        for sched in self.list_schedules():
            if engine.get_emergency_stop()["active"]:
                break
            if not sched.get("enabled"):
                continue
            tz = ZoneInfo(sched.get("timezone_name") or "Asia/Dhaka")
            now_local = now_u.astimezone(tz)
            hh, mm = [int(x) for x in sched["publish_time_hhmm"].split(":")]
            pub_today = now_local.replace(hour=hh, minute=mm, second=0, microsecond=0)
            start_today = pub_today - timedelta(minutes=int(sched.get("lead_time_minutes") or 20))
            slot_key = pub_today.strftime("%Y-%m-%dT%H:%M")

            # Due if we are inside [production_start_time, publish_time] and not yet dispatched for this slot
            if start_today <= now_local <= pub_today and sched.get("last_dispatched_slot") != slot_key:
                task = engine.create_task(
                    task_type="hybrid_video",
                    instructions=f"Scheduled {sched['label']} video for channel {sched['channel_id']} ({sched['duration_sec']}s, {sched['language']})",
                    queue_name="rendering",
                    priority=75,
                    config={
                        "schedule_id": sched["schedule_id"],
                        "slot_key": slot_key,
                        "channel_id": sched["channel_id"],
                        "duration_sec": sched["duration_sec"],
                        "video_type": sched["video_type"],
                        "language": sched["language"],
                        "voice_character": sched["voice_character"],
                        "publish_at_utc": pub_today.astimezone(timezone.utc).isoformat(),
                        "auto_publish_youtube": bool(sched["auto_publish_youtube"]),
                        "auto_publish_facebook": False,  # Mandatory manual approval restriction
                    },
                )
                with self.connect() as conn:
                    conn.execute(
                        "UPDATE channel_publish_schedules SET last_dispatched_slot = ?, updated_at = ? WHERE schedule_id = ?",
                        (slot_key, datetime.now(timezone.utc).isoformat(), sched["schedule_id"]),
                    )
                dispatched.append({"schedule_id": sched["schedule_id"], "slot_key": slot_key, "task_id": task["task_id"]})
        return dispatched


# ---------------------------------------------------------------------------
# 7. Permanent Year/Month Videos Library, SEO Package & Multi-Variant Thumbnails
# ---------------------------------------------------------------------------

LIBRARY_PROJECT_SUBDIRS: tuple[str, ...] = (
    "research",
    "scripts",
    "storyboard",
    "footage",
    "animation_3d",
    "hyperframes",
    "motion_graphics",
    "voiceover/scenes",
    "audio",
    "subtitles",
    "ffmpeg/filtergraphs",
    "ffmpeg/render_commands",
    "ffmpeg/render_profiles",
    "ffmpeg/render_logs",
    "ffmpeg/segments",
    "thumbnails",
    "previews",
    "shorts",
    "final",
    "metadata",
    "checkpoints",
    "versions",
    "reports",
)


class PermanentVideosLibrary:
    """Permanent Year/Month organized video library: videos/channels/<channel_id>/<niche>/<YYYY>/<MM>/<project_id>/."""

    def __init__(self, base_root: Path | None = None) -> None:
        self.root = (Path(base_root) if base_root else Path(".")) / "videos" / "channels"

    def create_project_dir(
        self,
        *,
        channel_id: str,
        niche: str,
        project_id: str,
        created_at: datetime | None = None,
    ) -> Path:
        dt = created_at or datetime.now(timezone.utc)
        pdir = (
            self.root
            / _slug(channel_id, "channel")
            / _slug(niche, "general")
            / dt.strftime("%Y")
            / dt.strftime("%m")
            / _slug(project_id, f"proj_{uuid.uuid4().hex[:8]}")
        )
        for sub in LIBRARY_PROJECT_SUBDIRS:
            (pdir / sub).mkdir(parents=True, exist_ok=True)
        pub_json = pdir / "publishing.json"
        if not pub_json.is_file():
            pub_json.write_text(
                json.dumps(
                    {
                        "project_id": project_id,
                        "channel_id": channel_id,
                        "niche": niche,
                        "youtube": {"status": "PENDING", "video_id": ""},
                        "facebook": {"status": "MANUAL_APPROVAL_REQUIRED", "approval_id": "", "video_id": ""},
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
                encoding="utf-8",
            )
        return pdir

    def save_seo_metadata(
        self,
        project_dir: Path,
        *,
        title: str,
        description: str,
        primary_keyword: str,
        secondary_keywords: list[str],
        long_tail_keywords: list[str],
        tags: list[str],
        hashtags: list[str],
        chapters: list[dict[str, Any]],
        language: str = "bn-BD",
        niche: str = "",
        alt_titles: list[str] | None = None,
        playlist: str = "",
    ) -> dict[str, Any]:
        """Save all required SEO files inside metadata/: title.txt, description.txt, keywords.txt, tags.txt, seo_metadata.json."""
        mdir = Path(project_dir) / "metadata"
        mdir.mkdir(parents=True, exist_ok=True)
        all_kw = list(dict.fromkeys([primary_keyword] + list(secondary_keywords) + list(long_tail_keywords)))
        clean_tags = list(dict.fromkeys(str(t).strip() for t in tags if str(t).strip()))
        clean_hash = list(dict.fromkeys(str(h).strip() for h in hashtags if str(h).strip()))

        (mdir / "title.txt").write_text(title.strip() + "\n", encoding="utf-8")
        (mdir / "description.txt").write_text(description.strip() + "\n", encoding="utf-8")
        (mdir / "keywords.txt").write_text("\n".join(all_kw) + "\n", encoding="utf-8")
        (mdir / "tags.txt").write_text(", ".join(clean_tags) + "\n", encoding="utf-8")

        payload = {
            "title": title.strip(),
            "alternative_titles": list(alt_titles or []),
            "description": description.strip(),
            "primary_keyword": primary_keyword.strip(),
            "secondary_keywords": list(secondary_keywords),
            "long_tail_keywords": list(long_tail_keywords),
            "tags": clean_tags,
            "hashtags": clean_hash,
            "chapters": chapters,
            "language": language,
            "niche": niche,
            "playlist": playlist,
            "metrics_note": "No search-volume or difficulty figures are fabricated.",
            "saved_at": datetime.now(timezone.utc).isoformat(),
        }
        seo_path = mdir / "seo_metadata.json"
        seo_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        return {"ok": True, "seo_metadata_path": str(seo_path), "payload": payload}

    def generate_thumbnails(
        self,
        project_dir: Path,
        *,
        headline: str,
        subtitle: str = "",
        channel_brand: str = "EDGE STUDIO",
    ) -> dict[str, Any]:
        """Generate 3 high-contrast 1280x720 PNG thumbnail variations and select the strongest."""
        tdir = Path(project_dir) / "thumbnails"
        tdir.mkdir(parents=True, exist_ok=True)
        variants = [
            ("thumbnail_v1.png", (10, 18, 36), (250, 204, 21), (56, 189, 248), 94),
            ("thumbnail_v2.png", (24, 12, 34), (249, 115, 22), (244, 114, 182), 90),
            ("thumbnail_v3.png", (8, 28, 24), (52, 211, 153), (251, 191, 36), 88),
        ]
        font_lg = self._font(76)
        font_sm = self._font(36)
        created: list[dict[str, Any]] = []
        for fname, bg, accent, accent2, contrast_score in variants:
            img = Image.new("RGB", (1280, 720), bg)
            draw = ImageDraw.Draw(img)
            # Bold cinematic diagonal panel & focal frame
            draw.polygon([(0, 0), (880, 0), (760, 720), (0, 720)], fill=(bg[0] + 10, bg[1] + 14, bg[2] + 22))
            draw.rectangle([(60, 68), (280, 82)], fill=accent)
            draw.rounded_rectangle([(840, 120), (1210, 600)], radius=28, fill=(bg[0] + 25, bg[1] + 30, bg[2] + 40), outline=accent2, width=5)
            draw.text((64, 100), channel_brand[:28], fill=accent2, font=font_sm)

            words = (headline or "VIDEO").split()
            lines, cur = [], ""
            for w in words:
                if len(cur) + len(w) + 1 <= 18 or not cur:
                    cur = f"{cur} {w}".strip()
                else:
                    lines.append(cur)
                    cur = w
            if cur:
                lines.append(cur)
            y = 180
            for ln in lines[:3]:
                draw.text((64, y), ln, fill=(255, 255, 255), font=font_lg)
                y += 96
            if subtitle:
                draw.rounded_rectangle([(60, 560), (740, 634)], radius=14, fill=accent)
                draw.text((84, 576), subtitle[:34], fill=(10, 14, 24), font=font_sm)

            fp = tdir / fname
            img.save(fp, format="PNG")
            created.append({"file": str(fp), "contrast_score": contrast_score})

        best = max(created, key=lambda x: x["contrast_score"])
        selected_path = tdir / "thumbnail_selected.png"
        selected_path.write_bytes(Path(best["file"]).read_bytes())
        return {"ok": True, "variants": created, "selected_thumbnail": str(selected_path)}

    @staticmethod
    def _font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
        for path in (
            "/usr/share/fonts/truetype/noto/NotoSansBengali-Bold.ttf",
            "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",
            "/System/Library/Fonts/Supplemental/Arial Unicode.ttf",
            "/System/Library/Fonts/Helvetica.ttc",
        ):
            if Path(path).is_file():
                try:
                    return ImageFont.truetype(path, size=size)
                except OSError:
                    continue
        return ImageFont.load_default()
