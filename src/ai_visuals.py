"""Gemini AI image generation fallback with FFmpeg Ken Burns zoom/pan animation."""

from __future__ import annotations

import base64
import concurrent.futures
import logging
import shutil
import subprocess
from pathlib import Path

from google import genai
from modules.meter import measured

logger = logging.getLogger(__name__)


class AIImageGenerator:
    """Generates cinematic scene visuals via Gemini Nano Banana and animates them with Ken Burns."""

    FALLBACK_MODELS: tuple[str, ...] = (
        "gemini-nano-banana-2.1",
        "gemini-3.1-flash-image",
    )

    def __init__(self, api_key: str, model: str = "gemini-nano-banana-2.1") -> None:
        self._model = model
        self._rate_limited = False
        self._quota_key = api_key
        self._client = (
            genai.Client(api_key=api_key, http_options={"retry_options": {"attempts": 1}, "timeout": 35_000})
            if api_key.strip()
            else None
        )

    def generate_scene_image(
        self,
        visual_query: str,
        narration: str,
        orientation: str,
        dest_png: Path,
    ) -> Path | None:
        """
        Generate a cinematic PNG illustration for a scene.
        Returns the saved PNG path, or None on failure/rate-limit (never crashes pipeline).
        """
        if not self._client or self._rate_limited:
            return None

        aspect_hint = "vertical 9:16 portrait composition" if orientation == "portrait" else "widescreen 16:9 cinematic composition"
        prompt = (
            f"Create a high-resolution, moody, cinematic photorealistic frame for a documentary video. "
            f"Visual subject: {visual_query}. "
            f"Scene context: {narration[:180]}. "
            f"Composition: {aspect_hint}, dramatic lighting, crisp detail, no text, no watermarks, no borders."
        )

        dest_png.parent.mkdir(parents=True, exist_ok=True)
        models = [self._model] + [m for m in self.FALLBACK_MODELS if m != self._model]

        for model_name in models:
            try:
                img_bytes = self._call_with_timeout(model_name, prompt, timeout_sec=35.0)
                if img_bytes:
                    import io
                    from PIL import Image
                    with Image.open(io.BytesIO(img_bytes)) as picture:
                        picture.convert("RGB").save(dest_png,"PNG")
                    logger.info("Generated AI scene image (%s) -> %s", model_name, dest_png.name)
                    return dest_png
            except Exception as exc:
                err_str = str(exc)
                logger.warning("AI image generation failed with %s: %s", model_name, exc)
                if "429" in err_str or "Too Many Requests" in err_str or "RESOURCE_EXHAUSTED" in err_str:
                    self._rate_limited = True
                    return None
                if "404" in err_str or "NOT_FOUND" in err_str:
                    continue
        return None

    def _call_with_timeout(self, model_name: str, prompt: str, timeout_sec: float = 35.0) -> bytes | None:
        pool = concurrent.futures.ThreadPoolExecutor(max_workers=1)
        future = pool.submit(self._generate_bytes, model_name, prompt)
        try:
            return future.result(timeout=timeout_sec)
        finally:
            pool.shutdown(wait=False, cancel_futures=True)

    def _generate_bytes(self, model_name: str, prompt: str) -> bytes | None:
        assert self._client is not None
        interaction = measured(self._client.interactions.create, _key=self._quota_key,
            model=model_name,
            input=prompt,
        )
        out_img = getattr(interaction, "output_image", None)
        if out_img and getattr(out_img, "data", None):
            return base64.b64decode(out_img.data)
        return None


def render_ken_burns_clip(
    image_path: Path,
    duration: float,
    width: int,
    height: int,
    fps: int,
    output_mp4: Path,
    zoom_in: bool = True,
) -> Path | None:
    """
    Animate a static image into a smooth Ken Burns motion MP4 using FFmpeg zoompan.
    Alternating zoom_in=True/False creates organic documentary motion across scenes.
    """
    ffmpeg_bin = _resolve_ffmpeg()
    if not ffmpeg_bin or not image_path.exists():
        return None

    total_frames = max(15, int(round(duration * fps)))
    # Pre-scale image slightly larger than target so zoompan stays crisp and avoids jitter
    scale_w = int(width * 1.25)
    scale_h = int(height * 1.25)

    if zoom_in:
        z_expr = f"1.0+0.12*on/{total_frames}"
    else:
        z_expr = f"1.12-0.12*on/{total_frames}"

    vf = (
        f"scale={scale_w}:{scale_h}:force_original_aspect_ratio=increase,"
        f"crop={scale_w}:{scale_h},"
        f"zoompan=z='{z_expr}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
        f":d={total_frames}:s={width}x{height}:fps={fps},"
        f"format=yuv420p"
    )

    cmd = [
        ffmpeg_bin,
        "-y",
        "-loop",
        "1",
        "-i",
        str(image_path),
        "-vf",
        vf,
        "-t",
        f"{duration:.3f}",
        "-c:v",
        "libx264",
        "-preset",
        "fast",
        "-crf",
        "20",
        "-an",
        str(output_mp4),
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if result.returncode != 0 or not output_mp4.exists() or output_mp4.stat().st_size == 0:
        logger.warning("Ken Burns FFmpeg render failed: %s", result.stderr[-400:])
        return None
    return output_mp4


def _resolve_ffmpeg() -> str | None:
    system_bin = shutil.which("ffmpeg")
    if system_bin:
        return system_bin
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return None
