"""Centralized Permanent File Storage, SHA-256 Integrity, Project Version Control, Smart YouTube Project Editor & Verified Backup/Restore."""

from __future__ import annotations

import hashlib
import io
import json
import logging
import os
import re
import shutil
import sqlite3
import threading
import time
import zipfile
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator

from config.settings import Settings

logger = logging.getLogger("modules.storage_manager")
_STORE_LOCK = threading.RLock()

STORAGE_SUBDIRS: tuple[str, ...] = (
    "tasks",
    "projects",
    "documents",
    "research",
    "images",
    "audio",
    "reports",
    "backups",
    "exports",
)

TASK_SUBDIRS: tuple[str, ...] = ("input", "output", "checkpoints", "logs", "versions")

VIDEO_CHANNEL_SUBDIRS: tuple[str, ...] = (
    "research",
    "scripts",
    "footage",
    "voiceover",
    "storyboard",
    "motion_graphics",
    "editing_project",
    "subtitles",
    "thumbnails",
    "shorts",
    "final",
    "metadata",
    "checkpoints",
    "versions",
    "reports",
)

# Dependency map for smart selective stage invalidation when editing a YouTube project
PROJECT_FIELD_STAGE_MAP: dict[str, list[str]] = {
    "title": ["seo_metadata"],
    "description": ["seo_metadata"],
    "seo_keywords": ["seo_metadata"],
    "tags": ["seo_metadata"],
    "hashtags": ["seo_metadata"],
    "target_country": ["seo_metadata"],
    "target_language": ["seo_metadata"],
    "category": ["seo_metadata"],
    "playlist": ["seo_metadata"],
    "publish_at": ["scheduled_publishing"],
    "thumbnail": ["thumbnail_generation"],
    "subtitles": ["subtitle_generation", "video_rendering"],
    "background_music": ["audio_engineering", "video_rendering"],
    "motion_graphics": ["motion_graphics", "video_rendering"],
    "footage": ["video_editing", "video_rendering"],
    "scene_duration": ["video_editing", "video_rendering"],
    "voiceover_model": ["voiceover_generation", "subtitle_generation", "video_rendering"],
    "voiceover_text": ["voiceover_generation", "subtitle_generation", "video_rendering"],
    "storyboard": ["footage_research", "video_editing", "video_rendering"],
    "script": ["storyboard_generation", "voiceover_generation", "subtitle_generation", "video_editing", "video_rendering"],
    "topic": ["topic_research", "script_generation", "storyboard_generation", "voiceover_generation", "subtitle_generation", "video_editing", "video_rendering", "seo_metadata"],
}


def _slug(val: str, fallback: str = "default") -> str:
    clean = re.sub(r"[^A-Za-z0-9\u0980-\u09ff_-]+", "_", (val or "").strip()).strip("_")
    return clean[:60] or fallback


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


class PermanentStorageManager:
    """
    Manages centralized permanent `storage/` and `videos/channels/` hierarchies,
    SQLite file registry with SHA-256 checksums, automatic version history & restore,
    smart dependency-aware YouTube project editing, and verified ZIP backup/restore.
    """

    def __init__(self, settings: Settings | None = None, *, base_root: Path | None = None) -> None:
        self.settings = settings or Settings()
        self.db_path = Path(self.settings.db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        root = Path(base_root) if base_root else Path(self.settings.output_dir).parent
        self.storage_root = root / "storage"
        self.videos_root = root / "videos" / "channels"
        self.ensure_root_dirs()
        self.initialize()

    def ensure_root_dirs(self) -> None:
        for sub in STORAGE_SUBDIRS:
            (self.storage_root / sub).mkdir(parents=True, exist_ok=True)
        self.videos_root.mkdir(parents=True, exist_ok=True)

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        with _STORE_LOCK:
            conn = sqlite3.connect(str(self.db_path), timeout=30.0)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode = WAL;")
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
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS managed_files (
                    file_id TEXT PRIMARY KEY,
                    file_name TEXT NOT NULL,
                    file_type TEXT NOT NULL DEFAULT 'file',
                    file_size INTEGER NOT NULL DEFAULT 0,
                    file_path TEXT NOT NULL UNIQUE,
                    sha256_checksum TEXT NOT NULL DEFAULT '',
                    version_number INTEGER NOT NULL DEFAULT 1,
                    task_id TEXT NOT NULL DEFAULT '',
                    project_id TEXT NOT NULL DEFAULT '',
                    integrity_status TEXT NOT NULL DEFAULT 'verified',
                    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
                    modified_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
                );
                CREATE TABLE IF NOT EXISTS file_versions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    file_path TEXT NOT NULL,
                    version_number INTEGER NOT NULL,
                    backup_path TEXT NOT NULL,
                    sha256_checksum TEXT NOT NULL DEFAULT '',
                    file_size INTEGER NOT NULL DEFAULT 0,
                    modified_by TEXT NOT NULL DEFAULT 'system',
                    change_note TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
                );
                CREATE TABLE IF NOT EXISTS system_backups (
                    backup_id TEXT PRIMARY KEY,
                    backup_path TEXT NOT NULL,
                    sha256_checksum TEXT NOT NULL,
                    size_bytes INTEGER NOT NULL DEFAULT 0,
                    file_count INTEGER NOT NULL DEFAULT 0,
                    verified INTEGER NOT NULL DEFAULT 0,
                    backup_type TEXT NOT NULL DEFAULT 'full',
                    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
                );
                """
            )

    # ------------------------------------------------------------------
    # Directory Scaffolds (Section 10)
    # ------------------------------------------------------------------
    def ensure_task_dir(self, task_id: str, metadata: dict[str, Any] | None = None) -> Path:
        base = self.storage_root / "tasks" / _slug(task_id, "task")
        for sub in TASK_SUBDIRS:
            (base / sub).mkdir(parents=True, exist_ok=True)
        meta_file = base / "metadata.json"
        if metadata is not None or not meta_file.exists():
            tmp = meta_file.with_suffix(".tmp")
            tmp.write_text(json.dumps(metadata or {"task_id": task_id}, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp, meta_file)
        return base

    def ensure_video_project_dir(self, channel_name: str, niche_name: str, project_id: str) -> Path:
        base = self.videos_root / _slug(channel_name, "main_channel") / _slug(niche_name, "general") / _slug(project_id, "project")
        for sub in VIDEO_CHANNEL_SUBDIRS:
            (base / sub).mkdir(parents=True, exist_ok=True)
        pub_json = base / "publishing.json"
        if not pub_json.exists():
            pub_json.write_text(
                json.dumps({"project_id": project_id, "channel": channel_name, "niche": niche_name, "published": False, "youtube_video_id": ""}, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        return base

    # ------------------------------------------------------------------
    # Safe Path Sandbox & Versioned Atomic File Operations (Section 11 & 12)
    # ------------------------------------------------------------------
    def _validate_managed_path(self, target: Path) -> Path:
        resolved = target.resolve()
        allowed = (self.storage_root.resolve(), self.videos_root.resolve(), Path(self.settings.output_dir).resolve())
        if not any(resolved == root or root in resolved.parents for root in allowed):
            raise PermissionError("Access denied: path is outside managed storage directories.")
        return resolved

    def register_file(
        self,
        path: Path,
        *,
        task_id: str = "",
        project_id: str = "",
        modified_by: str = "system",
        change_note: str = "",
    ) -> dict[str, Any]:
        """Register or update a permanent file with SHA-256 checksum & integrity status."""
        p = self._validate_managed_path(Path(path))
        if not p.is_file():
            raise FileNotFoundError(str(p))
        checksum = sha256_file(p)
        size = p.stat().st_size
        ftype = p.suffix.lstrip(".").lower() or "file"
        fid = hashlib.sha256(str(p).encode("utf-8")).hexdigest()[:16]

        with self.connect() as conn:
            existing = conn.execute("SELECT * FROM managed_files WHERE file_path = ?", (str(p),)).fetchone()
            ver = int(existing["version_number"]) if existing else 1
            if existing and existing["sha256_checksum"] != checksum:
                ver += 1
            conn.execute(
                """
                INSERT INTO managed_files (
                    file_id, file_name, file_type, file_size, file_path,
                    sha256_checksum, version_number, task_id, project_id, integrity_status
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'verified')
                ON CONFLICT(file_path) DO UPDATE SET
                    file_name = excluded.file_name,
                    file_size = excluded.file_size,
                    sha256_checksum = excluded.sha256_checksum,
                    version_number = ?,
                    task_id = CASE WHEN excluded.task_id != '' THEN excluded.task_id ELSE managed_files.task_id END,
                    project_id = CASE WHEN excluded.project_id != '' THEN excluded.project_id ELSE managed_files.project_id END,
                    integrity_status = 'verified',
                    modified_at = datetime('now', 'localtime')
                """,
                (fid, p.name, ftype, size, str(p), checksum, ver, task_id, project_id, ver),
            )
            row = conn.execute("SELECT * FROM managed_files WHERE file_path = ?", (str(p),)).fetchone()
            return dict(row)

    def save_versioned_file(
        self,
        path: Path,
        content: bytes | str,
        *,
        task_id: str = "",
        project_id: str = "",
        modified_by: str = "owner",
        change_note: str = "",
    ) -> dict[str, Any]:
        """Atomically save a file while preserving every previous version inside a sibling versions/ folder."""
        p = self._validate_managed_path(Path(path))
        p.parent.mkdir(parents=True, exist_ok=True)
        raw = content.encode("utf-8") if isinstance(content, str) else content

        # Snapshot existing file into versions/ BEFORE overwriting!
        if p.is_file():
            old_hash = sha256_file(p)
            old_size = p.stat().st_size
            with self.connect() as conn:
                cur_row = conn.execute("SELECT version_number FROM managed_files WHERE file_path = ?", (str(p),)).fetchone()
                old_ver = int(cur_row["version_number"]) if cur_row else 1
            ver_dir = p.parent / "versions"
            ver_dir.mkdir(parents=True, exist_ok=True)
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            ver_copy = ver_dir / f"{p.stem}.v{old_ver}_{stamp}{p.suffix}"
            shutil.copy2(p, ver_copy)
            with self.connect() as conn:
                conn.execute(
                    """
                    INSERT INTO file_versions (file_path, version_number, backup_path, sha256_checksum, file_size, modified_by, change_note)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (str(p), old_ver, str(ver_copy), old_hash, old_size, modified_by, change_note or "Auto-versioned before update"),
                )

        # Atomic write
        tmp = p.with_suffix(p.suffix + ".tmp")
        tmp.write_bytes(raw)
        os.replace(tmp, p)
        return self.register_file(p, task_id=task_id, project_id=project_id, modified_by=modified_by, change_note=change_note)

    def list_versions(self, path: Path) -> list[dict[str, Any]]:
        p = self._validate_managed_path(Path(path))
        with self.connect() as conn:
            return [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM file_versions WHERE file_path = ? ORDER BY version_number DESC, id DESC",
                    (str(p),),
                ).fetchall()
            ]

    def restore_version(self, path: Path, version_id: int, *, modified_by: str = "owner") -> dict[str, Any]:
        """Restore a previous version while preserving the current state as a new version snapshot."""
        p = self._validate_managed_path(Path(path))
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM file_versions WHERE id = ? AND file_path = ?",
                (int(version_id), str(p)),
            ).fetchone()
        if not row:
            raise ValueError(f"Version #{version_id} not found for {p.name}")
        bpath = Path(row["backup_path"])
        if not bpath.is_file():
            raise FileNotFoundError(f"Version backup missing: {bpath}")
        return self.save_versioned_file(
            p,
            bpath.read_bytes(),
            modified_by=modified_by,
            change_note=f"Restored from version v{row['version_number']}",
        )

    def verify_file_integrity(self, path: Path) -> dict[str, Any]:
        p = self._validate_managed_path(Path(path))
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM managed_files WHERE file_path = ?", (str(p),)).fetchone()
        if not p.is_file():
            status = "missing"
        elif row and row["sha256_checksum"] and sha256_file(p) != row["sha256_checksum"]:
            status = "corrupted"
        else:
            status = "verified"
        if row:
            with self.connect() as conn:
                conn.execute("UPDATE managed_files SET integrity_status = ? WHERE file_path = ?", (status, str(p)))
        return {"file_path": str(p), "integrity_status": status}

    def list_managed_files(self, *, project_id: str = "", task_id: str = "", query: str = "", limit: int = 200) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if project_id:
            clauses.append("project_id = ?")
            params.append(project_id)
        if task_id:
            clauses.append("task_id = ?")
            params.append(task_id)
        if query:
            clauses.append("(LOWER(file_name) LIKE ? OR LOWER(file_path) LIKE ?)")
            q = f"%{query.lower()}%"
            params.extend([q, q])
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(int(limit))
        with self.connect() as conn:
            return [dict(r) for r in conn.execute(f"SELECT * FROM managed_files {where} ORDER BY modified_at DESC LIMIT ?", params).fetchall()]

    def zip_folder_bytes(self, folder: Path) -> bytes:
        p = self._validate_managed_path(Path(folder))
        if not p.is_dir():
            raise NotADirectoryError(str(p))
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            for fp in p.rglob("*"):
                if fp.is_file():
                    zf.write(fp, fp.relative_to(p))
        return buf.getvalue()

    def storage_usage_summary(self) -> dict[str, Any]:
        def _dir_stats(root: Path) -> tuple[int, int]:
            total_b = 0
            cnt = 0
            if root.exists():
                for fp in root.rglob("*"):
                    if fp.is_file():
                        cnt += 1
                        total_b += fp.stat().st_size
            return cnt, total_b

        s_cnt, s_bytes = _dir_stats(self.storage_root)
        v_cnt, v_bytes = _dir_stats(self.videos_root)
        return {
            "storage_files": s_cnt,
            "storage_mb": round(s_bytes / (1024 * 1024), 2),
            "video_files": v_cnt,
            "videos_mb": round(v_bytes / (1024 * 1024), 2),
            "total_mb": round((s_bytes + v_bytes) / (1024 * 1024), 2),
        }

    # ------------------------------------------------------------------
    # Smart Dependency-Aware YouTube Project Editor (Section 13)
    # ------------------------------------------------------------------
    def edit_youtube_project(
        self,
        project_dir: Path,
        updates: dict[str, Any],
        *,
        project_id: str = "",
        modified_by: str = "owner",
    ) -> dict[str, Any]:
        """
        Apply targeted edits to a YouTube project with automatic versioning and
        minimal downstream stage invalidation (e.g., editing title/SEO NEVER triggers video rendering!).
        Never automatically republishes an already published video.
        """
        pdir = self._validate_managed_path(Path(project_dir))
        if not pdir.is_dir():
            raise FileNotFoundError(f"Project folder not found: {pdir}")

        affected_stages: list[str] = []
        changed_files: list[str] = []

        for field_name in updates.keys():
            for st_name in PROJECT_FIELD_STAGE_MAP.get(field_name, []):
                if st_name not in affected_stages:
                    affected_stages.append(st_name)

        # 1. SEO / Metadata fields -> versioned metadata/seo.json (ZERO video re-rendering!)
        seo_fields = ("title", "description", "seo_keywords", "tags", "hashtags", "target_country", "target_language", "category", "playlist", "publish_at")
        seo_updates = {k: updates[k] for k in seo_fields if k in updates}
        if seo_updates:
            seo_path = pdir / "metadata" / "seo.json"
            existing_seo: dict[str, Any] = {}
            if seo_path.is_file():
                try:
                    existing_seo = json.loads(seo_path.read_text(encoding="utf-8"))
                except Exception:
                    existing_seo = {}
            existing_seo.update(seo_updates)
            self.save_versioned_file(
                seo_path,
                json.dumps(existing_seo, ensure_ascii=False, indent=2),
                project_id=project_id,
                modified_by=modified_by,
                change_note=f"Updated SEO fields: {', '.join(sorted(seo_updates.keys()))}",
            )
            changed_files.append(str(seo_path))

        # 2. Script / Narration edit -> versioned scripts/script.txt
        if "script" in updates or "voiceover_text" in updates:
            txt = str(updates.get("script") if "script" in updates else updates.get("voiceover_text"))
            sc_path = pdir / "scripts" / "script.txt"
            self.save_versioned_file(
                sc_path, txt, project_id=project_id, modified_by=modified_by, change_note="Updated script/narration"
            )
            changed_files.append(str(sc_path))

        # 3. Subtitles edit -> versioned subtitles/subtitles.srt
        if "subtitles" in updates:
            srt_path = pdir / "subtitles" / "subtitles.srt"
            self.save_versioned_file(
                srt_path, str(updates["subtitles"]), project_id=project_id, modified_by=modified_by, change_note="Updated subtitles"
            )
            changed_files.append(str(srt_path))

        # 4. Storyboard edit -> versioned storyboard/storyboard.json
        if "storyboard" in updates:
            sb_path = pdir / "storyboard" / "storyboard.json"
            sb_val = updates["storyboard"]
            sb_txt = json.dumps(sb_val, ensure_ascii=False, indent=2) if not isinstance(sb_val, str) else sb_val
            self.save_versioned_file(
                sb_path, sb_txt, project_id=project_id, modified_by=modified_by, change_note="Updated storyboard"
            )
            changed_files.append(str(sb_path))

        # Check publishing status — NEVER auto-republish on local edit!
        already_published = False
        pub_path = pdir / "publishing.json"
        if pub_path.is_file():
            try:
                already_published = bool(json.loads(pub_path.read_text(encoding="utf-8")).get("published"))
            except Exception:
                already_published = False

        return {
            "ok": True,
            "project_dir": str(pdir),
            "changed_files": changed_files,
            "stages_to_regenerate": affected_stages,
            "needs_video_render": "video_rendering" in affected_stages,
            "needs_footage": "footage_research" in affected_stages,
            "auto_republish_blocked": already_published,
        }

    # ------------------------------------------------------------------
    # Verified Backup & Disaster Recovery (Section 16)
    # ------------------------------------------------------------------
    def create_verified_backup(self, *, include_videos: bool = False, backup_type: str = "full") -> dict[str, Any]:
        """Create a SHA-256 verified ZIP backup of SQLite DB, checkpoints, scripts, SEO, thumbnails, subtitles, logs & versions."""
        bid = f"BKP-{datetime.now().strftime('%Y%m%d_%H%M%S')}"
        bpath = self.storage_root / "backups" / f"{bid}.zip"
        tmp = bpath.with_suffix(".tmp.zip")
        file_count = 0

        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zf:
            # Consistent SQLite snapshot via sqlite3 backup API
            if self.db_path.is_file():
                snap_db = self.storage_root / "backups" / f".{bid}_snap.db"
                src = sqlite3.connect(str(self.db_path))
                dst = sqlite3.connect(str(snap_db))
                try:
                    src.backup(dst)
                finally:
                    dst.close()
                    src.close()
                zf.write(snap_db, f"database/{self.db_path.name}")
                snap_db.unlink(missing_ok=True)
                file_count += 1

            # Include storage/ (excluding backups/ itself)
            for fp in self.storage_root.rglob("*"):
                if fp.is_file() and (self.storage_root / "backups") not in fp.parents:
                    zf.write(fp, Path("storage") / fp.relative_to(self.storage_root))
                    file_count += 1

            # Include videos/channels metadata, scripts, research, thumbnails, subtitles, checkpoints, versions (and optionally MP4s)
            for fp in self.videos_root.rglob("*"):
                if not fp.is_file():
                    continue
                if not include_videos and fp.suffix.lower() in (".mp4", ".mov", ".mkv"):
                    continue
                zf.write(fp, Path("videos/channels") / fp.relative_to(self.videos_root))
                file_count += 1

        # Verify ZIP integrity (CRC test) BEFORE reporting success!
        with zipfile.ZipFile(tmp, "r") as zchk:
            bad = zchk.testzip()
            if bad is not None:
                tmp.unlink(missing_ok=True)
                raise RuntimeError(f"Backup integrity verification failed on entry: {bad}")

        os.replace(tmp, bpath)
        checksum = sha256_file(bpath)
        size = bpath.stat().st_size
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO system_backups (backup_id, backup_path, sha256_checksum, size_bytes, file_count, verified, backup_type)
                VALUES (?, ?, ?, ?, ?, 1, ?)
                """,
                (bid, str(bpath), checksum, size, file_count, backup_type),
            )
        return {
            "ok": True,
            "backup_id": bid,
            "backup_path": str(bpath),
            "sha256_checksum": checksum,
            "size_bytes": size,
            "file_count": file_count,
            "verified": True,
        }

    def list_backups(self, limit: int = 30) -> list[dict[str, Any]]:
        with self.connect() as conn:
            return [dict(r) for r in conn.execute("SELECT * FROM system_backups ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()]

    def restore_backup(self, backup_id: str, *, target_dir: Path | None = None, restore_db: bool = True) -> dict[str, Any]:
        """Verify SHA-256 checksum and restore files (and optionally SQLite database) from a verified backup."""
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM system_backups WHERE backup_id = ?", (backup_id,)).fetchone()
        if not row:
            raise ValueError(f"Backup not found: {backup_id}")
        bpath = Path(row["backup_path"])
        if not bpath.is_file():
            raise FileNotFoundError(f"Backup file missing: {bpath}")
        if sha256_file(bpath) != row["sha256_checksum"]:
            raise RuntimeError("Backup checksum mismatch — refusing to restore corrupted archive.")

        dest_root = Path(target_dir) if target_dir else self.storage_root.parent
        restored_files: list[str] = []
        with zipfile.ZipFile(bpath, "r") as zf:
            for member in zf.infolist():
                if member.is_dir():
                    continue
                rel = Path(member.filename)
                if ".." in rel.parts or rel.is_absolute():
                    continue
                if rel.parts[0] == "database":
                    if not restore_db:
                        continue
                    out_db = (dest_root / rel) if target_dir else self.db_path
                    out_db.parent.mkdir(parents=True, exist_ok=True)
                    tmp_db = out_db.with_suffix(".restore.tmp")
                    tmp_db.write_bytes(zf.read(member))
                    os.replace(tmp_db, out_db)
                    restored_files.append(str(out_db))
                else:
                    out_fp = dest_root / rel
                    out_fp.parent.mkdir(parents=True, exist_ok=True)
                    out_fp.write_bytes(zf.read(member))
                    restored_files.append(str(out_fp))
        return {"ok": True, "backup_id": backup_id, "restored_count": len(restored_files), "restored_files": restored_files[:50]}
