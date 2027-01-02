"""Synchronized SRT and Viral Word-by-Word ASS subtitle generators."""

from __future__ import annotations

import re
import json
import math
from pathlib import Path

from src.models import SceneAsset

# ASS colors are in &HAABBGGRR (BGR) hex format.
# Style lines take &HAABBGGRR (NO trailing &); inline override tags take {\c&HBBGGRR&}.
ASS_STYLE_HIGHLIGHT_COLORS: dict[str, str] = {
    "yellow": "&H0000FFFF",
    "cyan": "&H00FFFF00",
    "green": "&H0055FF55",
    "white": "&H00FFFFFF",
}
ASS_HIGHLIGHT_COLORS: dict[str, str] = {
    "yellow": "&H0000FFFF&",
    "cyan": "&H00FFFF00&",
    "green": "&H0055FF55&",
    "white": "&H00FFFFFF&",
}

_INVALID_SUB_PLACEHOLDERS_RE = re.compile(
    r"(?:(?<!\d)0{6,}(?!\d)|\b(?:NULL|undefined|NaN|None)\b|\{\{[^}]+\}\}|<[^>]+>|\ufffd|[\x00-\x08\x0b\x0c\x0e-\x1f])",
    re.IGNORECASE,
)


def sanitize_subtitle_text(text: str) -> str:
    """Remove invalid subtitle placeholders (000000, NULL, undefined, NaN, HTML/template tags, broken chars) while preserving real spoken numbers."""
    raw = str(text or "")
    # Preserve legitimate spoken numbers like 100000 or 2027; strip standalone 6+ zero placeholders (000000), NULL, undefined, NaN, {{var}}, HTML tags
    cleaned = re.sub(r"(?<!\d)0{6,}(?!\d)", " ", raw)
    cleaned = re.sub(r"\b(?:NULL|undefined|NaN)\b", " ", cleaned)
    cleaned = re.sub(r"\{\{[^}]+\}\}", " ", cleaned)
    cleaned = re.sub(r"</?[A-Za-z][^>]*>", " ", cleaned)
    cleaned = cleaned.replace("\ufffd", "")
    cleaned = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", cleaned)
    return " ".join(cleaned.split()).strip()


def detect_invalid_subtitle_artifacts(text: str) -> list[str]:
    """Return list of invalid placeholder/corrupt subtitle artifacts found in text."""
    found: list[str] = []
    s = str(text or "")
    if re.search(r"(?<!\d)0{6,}(?!\d)", s):
        found.append("invalid_zero_placeholder:000000")
    if re.search(r"\b(?:NULL|undefined|NaN)\b", s):
        found.append("invalid_null_or_nan_placeholder")
    if re.search(r"\{\{[^}]+\}\}", s):
        found.append("unresolved_template_variable")
    if re.search(r"</?[A-Za-z][^>]*>", s):
        found.append("raw_html_tag_in_subtitle")
    if "\ufffd" in s:
        found.append("broken_unicode_replacement_char")
    return found


def _format_srt_timestamp(seconds: float) -> str:
    """Format seconds as HH:MM:SS,mmm for SRT subtitles."""
    total_ms = max(0, int(round(seconds * 1000)))
    hours, rem = divmod(total_ms, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    secs, millis = divmod(rem, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{millis:03d}"


def _format_ass_timestamp(seconds: float) -> str:
    """Format seconds as H:MM:SS.cc (centiseconds) for ASS subtitles."""
    total_cs = max(0, int(round(seconds * 100)))
    hours, rem = divmod(total_cs, 360_000)
    minutes, rem = divmod(rem, 6_000)
    secs, cs = divmod(rem, 100)
    return f"{hours}:{minutes:02d}:{secs:02d}.{cs:02d}"


def _split_caption_chunks(text: str, max_chars: int = 44) -> list[str]:
    """Split narration into natural, readable subtitle chunks after removing invalid placeholders."""
    cleaned = sanitize_subtitle_text(text)
    if not cleaned:
        return []

    segments = re.split(r"(?<=[.!?;,:।])\s+", cleaned)
    chunks: list[str] = []

    for segment in segments:
        words = segment.split()
        current: list[str] = []
        current_len = 0
        for word in words:
            projected = current_len + len(word) + (1 if current else 0)
            if current and projected > max_chars:
                chunks.append(" ".join(current))
                current = [word]
                current_len = len(word)
            else:
                current.append(word)
                current_len = projected
        if current:
            chunks.append(" ".join(current))

    return chunks


def _escape_ass_text(text: str) -> str:
    """Safely prepare text for ASS Dialogue without producing broken literal backslashes or brace overrides."""
    cleaned = sanitize_subtitle_text(text)
    return cleaned.replace("{", "(").replace("}", ")").replace("\\", " ")


def speech_marks(asset):
    """Match Edge word offsets in 100 ns units, or fall back to scene timing."""
    try:
        rows = Path(str(asset.audio_path)+".words").read_text(encoding="utf8").splitlines()
        stamps = []
        for line in rows:
            row = json.loads(line)
            if row.get("type")!="WordBoundary":
                continue
            start = row["offset"]/10_000_000
            end = min(asset.audio_duration,start+row["duration"]/10_000_000)
            if not (math.isfinite(start) and 0<=start<end) or (stamps and stamps[-1][0]>=start):
                return []
            if stamps:
                stamps[-1][1] = min(stamps[-1][1],start)
            stamps.append([start,end])
        if len(stamps)==len(asset.scene.narration.split()):
            return stamps
    except (OSError,ValueError,KeyError,TypeError,AttributeError,OverflowError):
        pass
    return []


def generate_srt(
    scene_assets: list[SceneAsset],
    output_path: Path,
    max_chars_per_cue: int = 44,
) -> Path:
    """Generate an SRT subtitle file tightly synchronized to each scene's audio duration."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    entries: list[str] = []
    cue_index = 1
    cursor = 0.0

    for asset in scene_assets:
        scene_dur = asset.audio_duration
        chunks = _split_caption_chunks(asset.scene.narration, max_chars=max_chars_per_cue)
        if not chunks:
            cursor += scene_dur
            continue

        marks = speech_marks(asset)
        word_idx = 0
        total_chars = sum(max(1, len(c)) for c in chunks)
        scene_cursor = cursor

        for idx, chunk in enumerate(chunks):
            weight = max(1, len(chunk)) / total_chars
            cue_dur = scene_dur * weight
            start = scene_cursor
            end = (cursor + scene_dur) if idx == len(chunks) - 1 else (scene_cursor + cue_dur)
            if marks:
                start = cursor + marks[word_idx][0]
                word_idx += len(chunk.split())
                end = cursor + marks[word_idx-1][1]
            display_end = end

            entries.append(
                f"{cue_index}\n"
                f"{_format_srt_timestamp(start)} --> {_format_srt_timestamp(display_end)}\n"
                f"{chunk}\n"
            )
            cue_index += 1
            scene_cursor = end

        cursor += scene_dur

    output_path.write_text("\n".join(entries), encoding="utf-8")
    return output_path


def generate_viral_ass(
    scene_assets: list[SceneAsset],
    output_path: Path,
    width: int,
    height: int,
    font_name: str = "Noto Sans Bengali",
    position: str = "bottom",
    highlight_color: str = "yellow",
    words_per_group: int = 3,
) -> Path:
    """
    Generate Hormozi / Reels-style word-by-word highlighted ASS subtitles.

    Groups words into short punchy phrases (2-4 words) and highlights each spoken word
    in real time proportionally across each scene's exact audio duration.
    """
    output_path.parent.mkdir(parents=True, exist_ok=True)

    is_vertical = height > width
    font_size = 74 if is_vertical else 58
    # ASS Alignment: 2 = bottom-center, 5 = middle-center
    alignment = 5 if position == "center" else 2
    margin_v = 0 if position == "center" else (240 if is_vertical else 90)
    accent_bgr = ASS_HIGHLIGHT_COLORS.get(highlight_color.lower(), ASS_HIGHLIGHT_COLORS["yellow"])
    style_accent = ASS_STYLE_HIGHLIGHT_COLORS.get(highlight_color.lower(), ASS_STYLE_HIGHLIGHT_COLORS["yellow"])
    base_white = "&H00FFFFFF&"

    header = (
        "[Script Info]\n"
        "ScriptType: v4.00+\n"
        f"PlayResX: {width}\n"
        f"PlayResY: {height}\n"
        "ScaledBorderAndShadow: yes\n"
        "WrapStyle: 2\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, "
        "Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
        f"Style: Viral,{font_name},{font_size},&H00FFFFFF,{style_accent},&H00000000,&H96000000,"
        f"-1,0,0,0,100,100,0,0,1,5,3,{alignment},60,60,{margin_v},1\n\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )

    events: list[str] = []
    cursor = 0.0

    for asset in scene_assets:
        scene_dur = asset.audio_duration
        words = sanitize_subtitle_text(asset.scene.narration).split()
        if not words:
            cursor += scene_dur
            continue

        # Weight word durations by character length (minimum weight 2 for short words)
        weights = [max(2, len(w)) for w in words]
        total_weight = sum(weights)

        word_spans: list[tuple[str, float, float]] = []
        w_cursor = cursor
        for i, (word, wt) in enumerate(zip(words, weights)):
            dur = scene_dur * (wt / total_weight)
            w_end = (cursor + scene_dur) if i == len(words) - 1 else (w_cursor + dur)
            word_spans.append((word, w_cursor, w_end))
            w_cursor = w_end

        marks = speech_marks(asset)
        if marks:
            word_spans = [(w,cursor+a,cursor+b) for w,(a,b) in zip(words,marks)]

        # Group into punchy 2-4 word display chunks
        for g_start in range(0, len(word_spans), words_per_group):
            group = word_spans[g_start : g_start + words_per_group]
            for active_idx, (_, w_start, w_end) in enumerate(group):
                parts: list[str] = []
                for idx_in_group, (token, _, _) in enumerate(group):
                    safe_tok = _escape_ass_text(token)
                    if idx_in_group == active_idx:
                        # Highlight active word with accent color and subtle scale pop
                        parts.append(f"{{\\c{accent_bgr}\\fscx108\\fscy108}}{safe_tok}{{\\c{base_white}\\fscx100\\fscy100}}")
                    else:
                        parts.append(safe_tok)
                line_text = " ".join(parts)
                events.append(
                    f"Dialogue: 0,{_format_ass_timestamp(w_start)},{_format_ass_timestamp(w_end)},"
                    f"Viral,,0,0,0,,{line_text}"
                )

        cursor += scene_dur

    output_path.write_text(header + "\n".join(events) + "\n", encoding="utf-8")
    return output_path
