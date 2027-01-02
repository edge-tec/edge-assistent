"""SQLite helper repository for community interactions and viewer suggestions in video_brain.db."""

from __future__ import annotations

import sqlite3
import uuid
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator


class CommunityDB:
    """Thread-safe SQLite repository for interaction_logs and viewer_suggestions."""

    def __init__(self, db_path: Path | str = "database/video_brain.db") -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._schema_path = Path(__file__).parent / "schema_community.sql"
        self.initialize()

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path), timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def initialize(self) -> None:
        """Apply schema_community.sql idempotently."""
        sql = self._schema_path.read_text(encoding="utf-8")
        with self.connect() as conn:
            conn.executescript(sql)

    def claim_fb_reply(self, event: str) -> str | None:
        """Coordinate webhook and poller across processes sharing this SQLite file."""
        owner = uuid.uuid4().hex
        now = int(time.time())
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if conn.execute("SELECT 1 FROM interaction_logs WHERE external_id=?", (event,)).fetchone():
                return None
            claimed = conn.execute("""
                INSERT INTO fb_reply_claims VALUES (?, ?, 'preparing', ?)
                ON CONFLICT(external_id) DO UPDATE SET owner=excluded.owner, updated=excluded.updated
                WHERE phase='preparing' AND updated < ?
            """, (event, owner, now, now - 600)).rowcount
            return owner if claimed else None

    def begin_fb_dispatch(self, event: str, owner: str) -> bool:
        with self.connect() as conn:
            return bool(conn.execute("""
                UPDATE fb_reply_claims SET phase='dispatching',updated=?
                WHERE external_id=? AND owner=? AND phase='preparing'
                AND NOT EXISTS (SELECT 1 FROM interaction_logs WHERE external_id=?)
            """, (int(time.time()), event, owner, event)).rowcount)

    def finish_fb_reply(self, event: str, owner: str, rejected: bool = False) -> None:
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("""DELETE FROM fb_reply_claims WHERE external_id=? AND owner=?
                AND (phase='preparing' OR ? OR EXISTS
                     (SELECT 1 FROM interaction_logs WHERE external_id=?))""",
                         (event, owner, rejected, event))
            conn.execute("""UPDATE fb_reply_claims SET phase='review'
                WHERE external_id=? AND owner=? AND phase='dispatching'""", (event, owner))

    def is_already_replied(self, external_id: str) -> bool:
        """Return True if we have already logged a reply for this comment/DM external_id."""
        with self.connect() as conn:
            row = conn.execute(
                "SELECT 1 FROM interaction_logs WHERE external_id = ? LIMIT 1",
                (external_id,),
            ).fetchone()
            return row is not None

    def log_interaction(
        self,
        platform: str,
        interaction_type: str,
        external_id: str,
        user_text: str,
        bot_reply: str,
    ) -> int | None:
        """Insert a replied interaction (idempotent via UNIQUE external_id)."""
        with self.connect() as conn:
            cur = conn.execute(
                """
                INSERT OR IGNORE INTO interaction_logs
                    (platform, interaction_type, external_id, user_text, bot_reply)
                VALUES (?, ?, ?, ?, ?)
                """,
                (platform, interaction_type, external_id, user_text, bot_reply),
            )
            return int(cur.lastrowid) if cur.lastrowid else None

    def save_suggestion(
        self,
        platform: str,
        source_comment_id: str,
        raw_comment: str,
        extracted_topic: str,
        priority_score: int,
        status: str = "pending",
    ) -> int | None:
        """Save a constructive viewer suggestion (idempotent via UNIQUE source_comment_id)."""
        clamped_score = max(1, min(10, int(priority_score)))
        with self.connect() as conn:
            cur = conn.execute(
                """
                INSERT OR IGNORE INTO viewer_suggestions
                    (platform, source_comment_id, raw_comment, extracted_topic, priority_score, status)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (platform, source_comment_id, raw_comment, extracted_topic.strip(), clamped_score, status),
            )
            return int(cur.lastrowid) if cur.lastrowid else None

    def get_recent_logs(
        self,
        limit: int = 100,
        platform: str = "",
        interaction_type: str = "",
    ) -> list[dict[str, Any]]:
        """Return recent saved interaction logs (comments & Messenger DMs) newest first."""
        clauses: list[str] = []
        params: list[Any] = []
        if platform:
            clauses.append("platform = ?")
            params.append(platform)
        if interaction_type:
            clauses.append("interaction_type = ?")
            params.append(interaction_type)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(int(limit))
        with self.connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM interaction_logs {where} ORDER BY id DESC LIMIT ?",
                params,
            ).fetchall()
            return [dict(r) for r in rows]

    def get_facebook_stats(self) -> dict[str, int]:
        """Return aggregate counts of saved Facebook comments & Messenger DMs."""
        with self.connect() as conn:
            total_comments = conn.execute(
                "SELECT COUNT(*) FROM interaction_logs WHERE platform = 'facebook' AND interaction_type = 'comment'"
            ).fetchone()[0]
            total_dms = conn.execute(
                "SELECT COUNT(*) FROM interaction_logs WHERE platform = 'facebook' AND interaction_type = 'dm'"
            ).fetchone()[0]
            today_total = conn.execute(
                "SELECT COUNT(*) FROM interaction_logs WHERE platform = 'facebook' AND date(replied_at) = date('now', 'localtime')"
            ).fetchone()[0]
            return {
                "total_comments_replied": int(total_comments),
                "total_dms_replied": int(total_dms),
                "total_interactions": int(total_comments + total_dms),
                "today_replied": int(today_total),
            }

    def get_pending_suggestions(self, min_score: int = 6, limit: int = 20) -> list[dict[str, Any]]:
        """Return pending viewer suggestions with priority_score >= min_score ordered highest first."""
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM viewer_suggestions
                WHERE status = 'pending' AND priority_score >= ?
                ORDER BY priority_score DESC, created_at DESC
                LIMIT ?
                """,
                (min_score, limit),
            ).fetchall()
            return [dict(r) for r in rows]


# ------------------------------------------------------------------------------
# Module-level convenience functions using default DB path
# ------------------------------------------------------------------------------
def is_already_replied(external_id: str, db_path: Path | str = "database/video_brain.db") -> bool:
    return CommunityDB(db_path).is_already_replied(external_id)


def log_interaction(
    platform: str,
    interaction_type: str,
    external_id: str,
    user_text: str,
    bot_reply: str,
    db_path: Path | str = "database/video_brain.db",
) -> int | None:
    return CommunityDB(db_path).log_interaction(platform, interaction_type, external_id, user_text, bot_reply)


def save_suggestion(
    platform: str,
    source_comment_id: str,
    raw_comment: str,
    extracted_topic: str,
    priority_score: int,
    status: str = "pending",
    db_path: Path | str = "database/video_brain.db",
) -> int | None:
    return CommunityDB(db_path).save_suggestion(
        platform, source_comment_id, raw_comment, extracted_topic, priority_score, status
    )


def get_pending_suggestions(
    min_score: int = 6,
    limit: int = 20,
    db_path: Path | str = "database/video_brain.db",
) -> list[dict[str, Any]]:
    return CommunityDB(db_path).get_pending_suggestions(min_score=min_score, limit=limit)
