"""Offline test inputs. Never load this module in the worker."""
import json
import wave
from pathlib import Path
from typing import Any, Callable
from PIL import Image, ImageDraw, ImageFont
from modules.task_engine import InsufficientResourcesError, PersistentTaskEngine
from modules.render_recovery import (SegmentRenderRecoveryEngine, VIDEO_STAGES_26,
    ensure_video_project_storage, probe_media_integrity)

def run_recoverable_video_task(
    task: dict[str, Any],
    engine: PersistentTaskEngine,
    *,
    videos_root: Path | None = None,
    render_engine: SegmentRenderRecoveryEngine | None = None,
    uploader: Callable[[Path, dict[str, Any]], str] | None = None,
) -> dict[str, Any]:
    """Synthetic inputs for repeatable offline FFmpeg fault injection only."""
    tid = task["task_id"]
    cfg = json.loads(task.get("config_json") or "{}")
    channel_name = str(cfg.get("channel_name") or "main_channel")
    niche_name = str(cfg.get("niche_name") or engine.settings.channel_niche or "general")
    topic = str(cfg.get("topic") or task.get("instructions") or "Autonomous Video").strip()
    publish_enabled = bool(cfg.get("publish_youtube", False))
    v_root = videos_root or (Path(engine.settings.output_dir).parent / "videos")
    proj_dir = ensure_video_project_storage(v_root, channel_name, niche_name, tid)

    # Check disk capacity before heavy stages
    ok_res, res_msg, _ = engine.resources.check_capacity_for_queue("rendering")
    if not ok_res:
        raise InsufficientResourcesError(res_msg)

    done_cps = engine.get_checkpoints(tid)
    renderer = render_engine or SegmentRenderRecoveryEngine(prefer_gpu=bool(cfg.get("prefer_gpu", False)))

    def _run_stage(idx: int, stage_name: str, status_label: str, fn: Callable[[], tuple[dict[str, Any], str]]) -> dict[str, Any]:
        engine.check_not_cancelled(tid)
        if stage_name in done_cps:
            art = done_cps[stage_name].get("artifact_path") or ""
            if not art or Path(art).exists():
                return done_cps[stage_name]["payload"]
        pct = round((idx / len(VIDEO_STAGES_26)) * 100.0, 1)
        engine.update_task(tid, status=status_label, current_stage=stage_name, progress_pct=pct)
        payload, art_path = fn()
        # Persist checkpoint BOTH to checkpoints/<stage>.json AND SQLite task_checkpoints
        (proj_dir / "checkpoints" / f"{stage_name}.json").write_text(
            json.dumps({"stage": stage_name, "artifact_path": art_path, "payload": payload}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        engine.save_checkpoint(tid, stage_name, payload, artifact_path=art_path)
        done_cps[stage_name] = {"stage_name": stage_name, "payload": payload, "artifact_path": art_path}
        return payload

    def _on_api_switch(frm: str, to: str, reason: str) -> None:
        engine.update_task(tid, status="Switching API", active_provider=to, backup_provider=frm)
        engine.log(tid, f"Auto-switched AI provider: {frm} -> {to} ({reason})", level="WARNING", stage="api_failover")
        engine.notify("api_switched", tid, "AI Provider Auto-Switched", f"Task {tid}: {frm} -> {to} ({reason})")

    # Stages 1-5: Research & SEO Keyword Foundation
    for idx, st_name in enumerate(VIDEO_STAGES_26[:5], 1):
        def _mk_research(sn: str = st_name) -> tuple[dict[str, Any], str]:
            out = proj_dir / "research" / f"{sn}.json"
            data = {"stage": sn, "topic": topic, "niche": niche_name, "channel": channel_name}
            out.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            return data, str(out)
        _run_stage(idx, st_name, "Processing", _mk_research)

    # Stage 6: Script Generation via Multi-API Failover Manager (context-preserving auto-switch!)
    def _stage_script() -> tuple[dict[str, Any], str]:
        script_path = proj_dir / "script" / "script.txt"
        if cfg.get("use_ai_failover", True) and engine.failover.configured_providers():
            res = engine.failover.execute_with_failover(
                prompt=f"Write a concise 4-scene YouTube script about: {topic}",
                system_instruction="You are a professional YouTube documentary scriptwriter.",
                task_id=tid,
                on_switch=_on_api_switch,
            )
            script_text = res["text"]
            prov_id = res["provider_id"]
            engine.update_task(tid, active_provider=prov_id)
        else:
            script_text = f"Scene 1: Hook for {topic}.\nScene 2: Deep dive.\nScene 3: Proof.\nScene 4: Conclusion."
            prov_id = "local_template"
        script_path.write_text(script_text, encoding="utf-8")
        return {"provider": prov_id, "length": len(script_text)}, str(script_path)

    script_info = _run_stage(6, VIDEO_STAGES_26[5], "Processing", _stage_script)

    # Stages 7-11: Storyboard, Scene Planning, Footage, AI Images (4 crisp scene frames for 4 segments)
    scene_count = int(cfg.get("segment_count", 4))
    scene_imgs: list[Path] = []
    for s_i in range(1, scene_count + 1):
        scene_imgs.append(proj_dir / "images" / f"scene_{s_i:02d}.png")

    def _stage_storyboard() -> tuple[dict[str, Any], str]:
        sb = proj_dir / "storyboard" / "storyboard.json"
        sb_data = {"topic": topic, "scenes": [{"id": i, "image": str(p)} for i, p in enumerate(scene_imgs, 1)]}
        sb.write_text(json.dumps(sb_data, ensure_ascii=False, indent=2), encoding="utf-8")
        return sb_data, str(sb)

    _run_stage(7, VIDEO_STAGES_26[6], "Processing", _stage_storyboard)
    _run_stage(8, VIDEO_STAGES_26[7], "Processing", lambda: ({"scenes": scene_count}, str(proj_dir / "storyboard" / "storyboard.json")))
    _run_stage(9, VIDEO_STAGES_26[8], "Processing", lambda: ({"footage_ready": True}, ""))

    def _stage_images() -> tuple[dict[str, Any], str]:
        palette = [(15, 23, 42), (30, 41, 59), (17, 24, 39), (23, 37, 84)]
        for i, ip in enumerate(scene_imgs, 1):
            if not ip.is_file():
                img = Image.new("RGB", (1280, 720), palette[(i - 1) % len(palette)])
                d = ImageDraw.Draw(img)
                d.rectangle([0, 0, 1280, 14], fill=(37, 99, 235))
                d.text((64, 320), f"{topic[:36]} · Scene {i}", fill=(248, 250, 252), font=ImageFont.load_default())
                img.save(ip, format="PNG")
        return {"images": [str(p) for p in scene_imgs]}, str(scene_imgs[0])

    _run_stage(10, VIDEO_STAGES_26[9], "Processing", _stage_images)
    _run_stage(11, VIDEO_STAGES_26[10], "Processing", lambda: ({"ai_video_ready": True}, ""))

    # Stage 12: Voiceover Generation (durable WAV/MP3)
    def _stage_voiceover() -> tuple[dict[str, Any], str]:
        vo_wav = proj_dir / "voiceover" / "master_voiceover.wav"
        dur = max(4.0, scene_count * 2.0)
        with wave.open(str(vo_wav), "wb") as wf:
            wf.setnchannels(2)
            wf.setsampwidth(2)
            wf.setframerate(48000)
            wf.writeframes(b"\x00\x00\x00\x00" * int(dur * 48000))
        return {"duration_sec": dur}, str(vo_wav)

    _run_stage(12, VIDEO_STAGES_26[11], "Processing", _stage_voiceover)
    vo_path = proj_dir / "voiceover" / "master_voiceover.wav"

    # Stages 13-17: Music, SFX, Subtitles, Motion Graphics, Editing Prep
    _run_stage(13, VIDEO_STAGES_26[12], "Processing", lambda: ({"music": "ambient_ducked"}, ""))
    _run_stage(14, VIDEO_STAGES_26[13], "Processing", lambda: ({"sfx": "transitions"}, ""))

    def _stage_subtitles() -> tuple[dict[str, Any], str]:
        srt = proj_dir / "subtitles" / "subtitles.srt"
        srt.write_text(f"1\n00:00:00,000 --> 00:00:04,000\n{topic}\n", encoding="utf-8")
        return {"srt": str(srt)}, str(srt)

    _run_stage(15, VIDEO_STAGES_26[14], "Processing", _stage_subtitles)
    _run_stage(16, VIDEO_STAGES_26[15], "Processing", lambda: ({"motion_graphics": "lower_third+cta"}, ""))
    _run_stage(17, VIDEO_STAGES_26[16], "Processing", lambda: ({"timeline_ready": True}, ""))

    # Stage 18: Segment-Based Recoverable Video Rendering
    final_mp4 = proj_dir / "final" / "final_video.mp4"

    def _stage_render() -> tuple[dict[str, Any], str]:
        def _seg_cb(done_i: int, tot: int, sp: Path) -> None:
            pct = round(65.0 + (done_i / tot) * 15.0, 1)
            engine.update_task(tid, status="Rendering", current_stage=f"18_video_rendering_seg_{done_i}/{tot}", progress_pct=pct)

        r_res = renderer.render_segments_and_stitch(
            scene_images=scene_imgs,
            voiceover_path=vo_path,
            segments_dir=proj_dir / "render_segments",
            final_mp4=final_mp4,
            on_segment_done=_seg_cb,
            check_cancel=lambda: engine.check_not_cancelled(tid),
        )
        engine.notify("video_rendered", tid, "Video Successfully Rendered", f"Task {tid} rendered -> {final_mp4.name}")
        return r_res, str(final_mp4)

    render_info = _run_stage(18, VIDEO_STAGES_26[17], "Rendering", _stage_render)

    # Stages 19-22: Thumbnail + SEO Metadata
    def _stage_thumb() -> tuple[dict[str, Any], str]:
        tp = proj_dir / "thumbnails" / "selected_thumbnail.png"
        img = Image.new("RGB", (1280, 720), (15, 23, 42))
        ImageDraw.Draw(img).text((80, 320), topic[:42], fill=(250, 204, 21), font=ImageFont.load_default())
        img.save(tp, format="PNG")
        return {"thumbnail": str(tp)}, str(tp)

    _run_stage(19, VIDEO_STAGES_26[18], "Processing", _stage_thumb)
    seo_file = proj_dir / "metadata" / "seo.json"

    def _stage_seo() -> tuple[dict[str, Any], str]:
        seo = {"title": topic[:95], "description": f"{topic} — Autonomous AI Video", "tags": [topic, niche_name]}
        seo_file.write_text(json.dumps(seo, ensure_ascii=False, indent=2), encoding="utf-8")
        return seo, str(seo_file)

    seo_data = _run_stage(20, VIDEO_STAGES_26[19], "Processing", _stage_seo)
    _run_stage(21, VIDEO_STAGES_26[20], "Processing", lambda: ({"description_ready": True}, str(seo_file)))
    _run_stage(22, VIDEO_STAGES_26[21], "Processing", lambda: ({"tags_ready": True}, str(seo_file)))

    # Stages 23-24: Video Quality Integrity Validation & Final Storage
    def _stage_validate() -> tuple[dict[str, Any], str]:
        chk = probe_media_integrity(final_mp4)
        if not chk["valid"]:
            raise RuntimeError(f"Output validation failed: {chk['error']}")
        return chk, str(final_mp4)

    _run_stage(23, VIDEO_STAGES_26[22], "Validating", _stage_validate)
    _run_stage(24, VIDEO_STAGES_26[23], "Validating", lambda: ({"stored": str(final_mp4)}, str(final_mp4)))

    # Stages 25-26: Upload-Only Recoverable YouTube Publishing (NEVER regenerates final_mp4 on retry!)
    def _stage_publish() -> tuple[dict[str, Any], str]:
        if not publish_enabled:
            return {"published": False, "mode": "local_ready"}, str(final_mp4)
        if uploader is not None:
            yt_id = uploader(final_mp4, seo_data)
        else:
            raise ValueError("Test uploader required")
        if not yt_id:
            raise RuntimeError("YouTube upload did not return a video_id")
        engine.notify("video_published", tid, "Video Successfully Published", f"YouTube ID: {yt_id} (https://youtu.be/{yt_id})")
        return {"published": True, "youtube_video_id": yt_id, "url": f"https://youtu.be/{yt_id}"}, str(final_mp4)

    pub_info = _run_stage(25, VIDEO_STAGES_26[24], "Processing", _stage_publish)
    _run_stage(26, VIDEO_STAGES_26[25], "Validating", lambda: ({"verified": True, **pub_info}, str(final_mp4)))

    return {
        "output_path": str(final_mp4),
        "project_dir": str(proj_dir),
        "assets": {
            "final_video": str(final_mp4),
            "thumbnail": str(proj_dir / "thumbnails" / "selected_thumbnail.png"),
            "script": str(proj_dir / "script" / "script.txt"),
            "subtitles": str(proj_dir / "subtitles" / "subtitles.srt"),
            "seo": str(seo_file),
            "youtube_video_id": pub_info.get("youtube_video_id", ""),
        },
        "render_info": render_info,
        "script_info": script_info,
    }
