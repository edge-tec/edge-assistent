"""Backend-Enforced Facebook Manual Approval Gateway.

MANDATORY RESTRICTION:
No generated video, Facebook Reel, video post, scheduled video, cross-platform distribution,
background worker, or AI agent may upload or publish a video to a Facebook Page without
an explicit, version-bound (SHA-256 + target Page ID) owner approval record.

This gateway does NOT restrict unrelated authorized Facebook Messenger or comment auto-replies.
"""

from __future__ import annotations

import hashlib
import logging
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from config.settings import Settings

logger = logging.getLogger("modules.fb_approval_gateway")
_LOCK = threading.RLock()


class FacebookApprovalRequiredError(PermissionError):
    """Raised when any backend service attempts to upload/publish a video to Facebook without explicit owner approval."""

    def __init__(self, message: str, approval_record: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.approval_record = approval_record or {}


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


class FacebookManualApprovalGateway:
    """Persistent backend gate enforcing explicit owner approval for every Facebook video upload."""

    def __init__(self, settings: Settings | None = None, *, db_path: Path | str | None = None) -> None:
        self.settings = settings or Settings()
        self.db_path = Path(db_path) if db_path is not None else Path(self.settings.db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.initialize()

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        with _LOCK:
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
                CREATE TABLE IF NOT EXISTS fb_video_approvals (
                    approval_id TEXT PRIMARY KEY,
                    project_id TEXT NOT NULL DEFAULT '',
                    video_path TEXT NOT NULL,
                    video_sha256 TEXT NOT NULL,
                    title TEXT NOT NULL,
                    description TEXT NOT NULL DEFAULT '',
                    target_page_id TEXT NOT NULL,
                    publish_at TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'PENDING_APPROVAL',
                    approved_by TEXT NOT NULL DEFAULT '',
                    approved_at TEXT NOT NULL DEFAULT '',
                    rejected_reason TEXT NOT NULL DEFAULT '',
                    fb_video_id TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_fb_app_status ON fb_video_approvals(status, created_at DESC)"
            )

    def queue_for_approval(
        self,
        *,
        video_path: Path,
        title: str,
        description: str,
        target_page_id: str,
        project_id: str = "",
        publish_at: str = "",
        notify_owner: bool = True,
    ) -> dict[str, Any]:
        """Save a Facebook video preview in the pending approval queue and notify the owner."""
        vp = Path(video_path)
        if not vp.is_file():
            raise FileNotFoundError(f"Video file not found for Facebook approval queue: {vp}")
        page_id = str(target_page_id or self.settings.fb_page_id or "").strip()
        if not page_id:
            page_id = "unconfigured_page"
        digest = _sha256_file(vp)
        now = datetime.now(timezone.utc).isoformat()

        with self.connect() as conn:
            existing = conn.execute(
                """SELECT * FROM fb_video_approvals
                   WHERE video_sha256 = ? AND target_page_id = ? AND status IN ('PENDING_APPROVAL', 'APPROVED')
                   ORDER BY created_at DESC LIMIT 1""",
                (digest, page_id),
            ).fetchone()
            if existing:
                return dict(existing)

            approval_id = f"fbapp_{uuid.uuid4().hex[:12]}"
            conn.execute(
                """INSERT INTO fb_video_approvals (
                    approval_id, project_id, video_path, video_sha256, title, description,
                    target_page_id, publish_at, status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'PENDING_APPROVAL', ?, ?)""",
                (
                    approval_id,
                    project_id,
                    str(vp.resolve()),
                    digest,
                    (title or vp.stem)[:250],
                    (description or "")[:2000],
                    page_id,
                    publish_at or "",
                    now,
                    now,
                ),
            )
            row = dict(conn.execute("SELECT * FROM fb_video_approvals WHERE approval_id = ?", (approval_id,)).fetchone())

        if notify_owner:
            try:
                from modules.proactive_engine import ProactiveEngine
                ProactiveEngine(self.settings, db_path=self.db_path).create_alert(
                    alert_key=f"fb_video_approval:{row['approval_id']}",
                    alert_type="facebook_video_approval",
                    severity="high",
                    title=f"📘 Facebook ভিডিও অ্যাপ্রুভাল প্রয়োজন: {row['title'][:60]}",
                    message=(
                        f"Approval ID: {row['approval_id']} | Target Page: {page_id} | "
                        f"ফাইল: {vp.name} — আপনার সরাসরি অনুমোদন ছাড়া Facebook-এ আপলোড করা হবে না।"
                    ),
                    notify_telegram=not self.settings.dry_run,
                )
            except Exception as exc:
                logger.debug("Owner notification skipped for FB approval %s: %s", row["approval_id"], exc)

        return row

    def approve(self, approval_id: str, *, approved_by: str = "owner") -> dict[str, Any]:
        """Explicitly approve a specific Facebook video version for its exact target Page."""
        now = datetime.now(timezone.utc).isoformat()
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM fb_video_approvals WHERE approval_id = ?", (approval_id,)).fetchone()
            if not row:
                raise ValueError(f"Facebook approval record '{approval_id}' not found.")
            if row["status"] == "PUBLISHED":
                return dict(row)
            conn.execute(
                """UPDATE fb_video_approvals
                   SET status = 'APPROVED', approved_by = ?, approved_at = ?, updated_at = ?
                   WHERE approval_id = ?""",
                (approved_by.strip() or "owner", now, now, approval_id),
            )
            return dict(conn.execute("SELECT * FROM fb_video_approvals WHERE approval_id = ?", (approval_id,)).fetchone())

    def reject(self, approval_id: str, *, reason: str = "") -> dict[str, Any]:
        """Reject a queued Facebook video so it remains unpublished."""
        now = datetime.now(timezone.utc).isoformat()
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM fb_video_approvals WHERE approval_id = ?", (approval_id,)).fetchone()
            if not row:
                raise ValueError(f"Facebook approval record '{approval_id}' not found.")
            conn.execute(
                """UPDATE fb_video_approvals
                   SET status = 'REJECTED', rejected_reason = ?, updated_at = ?
                   WHERE approval_id = ?""",
                ((reason or "Owner declined")[:300], now, approval_id),
            )
            return dict(conn.execute("SELECT * FROM fb_video_approvals WHERE approval_id = ?", (approval_id,)).fetchone())

    def verify_explicit_approval(
        self,
        *,
        approval_id: str,
        video_path: Path,
        target_page_id: str,
    ) -> dict[str, Any]:
        """Verify that an explicit APPROVED record exists for this EXACT video SHA-256 and EXACT target Facebook Page."""
        aid = str(approval_id or "").strip()
        vp = Path(video_path)
        page_id = str(target_page_id or "").strip()
        if not aid:
            raise FacebookApprovalRequiredError(
                "Facebook video publishing is strictly blocked without explicit owner approval_id."
            )
        if not vp.is_file():
            raise FacebookApprovalRequiredError(f"Video file missing for approval verification: {vp}")
        current_hash = _sha256_file(vp)
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM fb_video_approvals WHERE approval_id = ?", (aid,)).fetchone()
        if not row:
            raise FacebookApprovalRequiredError(f"Invalid or unknown Facebook approval_id: {aid}")
        rec = dict(row)
        if rec["status"] != "APPROVED":
            raise FacebookApprovalRequiredError(
                f"Facebook approval '{aid}' is not APPROVED (current status: {rec['status']}).",
                approval_record=rec,
            )
        if rec["video_sha256"] != current_hash:
            raise FacebookApprovalRequiredError(
                f"Video file was modified after approval '{aid}' (SHA-256 mismatch). Re-approval required.",
                approval_record=rec,
            )
        if rec["target_page_id"] != page_id:
            raise FacebookApprovalRequiredError(
                f"Target Facebook Page '{page_id}' does not match approved Page '{rec['target_page_id']}'.",
                approval_record=rec,
            )
        return rec

    def mark_published(self, approval_id: str, fb_video_id: str) -> dict[str, Any]:
        now = datetime.now(timezone.utc).isoformat()
        with self.connect() as conn:
            conn.execute(
                """UPDATE fb_video_approvals
                   SET status = 'PUBLISHED', fb_video_id = ?, updated_at = ?
                   WHERE approval_id = ?""",
                (str(fb_video_id), now, approval_id),
            )
            row = conn.execute("SELECT * FROM fb_video_approvals WHERE approval_id = ?", (approval_id,)).fetchone()
            return dict(row) if row else {}

    def list_queue(self, status: str = "", limit: int = 50) -> list[dict[str, Any]]:
        with self.connect() as conn:
            if status:
                rows = conn.execute(
                    "SELECT * FROM fb_video_approvals WHERE status = ? ORDER BY created_at DESC LIMIT ?",
                    (status.strip().upper(), max(1, min(200, int(limit)))),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM fb_video_approvals ORDER BY created_at DESC LIMIT ?",
                    (max(1, min(200, int(limit))),),
                ).fetchall()
            return [dict(r) for r in rows]
