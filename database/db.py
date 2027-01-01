"""SQLite repository layer for video_brain.db (structured for easy PostgreSQL migration)."""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator


class VideoBrainDB:
    """Clean repository wrapper over SQLite for all 5 core tables."""

    def __init__(self, db_path: Path | str = "database/video_brain.db") -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._schema_path = Path(__file__).parent / "schema.sql"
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
        """Apply schema.sql idempotently and run safe column migrations."""
        schema_sql = self._schema_path.read_text(encoding="utf-8")
        with self.connect() as conn:
            conn.executescript(schema_sql)
            # Safe migration: ensure viewer_suggestions.author exists even if created by older schema
            cols = {row["name"] for row in conn.execute("PRAGMA table_info(viewer_suggestions)").fetchall()}
            if "author" not in cols:
                conn.execute("ALTER TABLE viewer_suggestions ADD COLUMN author TEXT NOT NULL DEFAULT 'Viewer'")

    # ------------------------------------------------------------------
    # 1. videos
    # ------------------------------------------------------------------
    def insert_video(
        self,
        platform: str,
        platform_video_id: str,
        video_format: str,
        topic: str,
        title: str,
        hook_text: str,
        file_path: str = "",
        published_at: str | None = None,
    ) -> int:
        with self.connect() as conn:
            if published_at:
                cur = conn.execute(
                    """
                    INSERT INTO videos (platform, platform_video_id, format, topic, title, hook_text, file_path, published_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (platform, platform_video_id, video_format, topic, title, hook_text, file_path, published_at),
                )
            else:
                cur = conn.execute(
                    """
                    INSERT INTO videos (platform, platform_video_id, format, topic, title, hook_text, file_path)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (platform, platform_video_id, video_format, topic, title, hook_text, file_path),
                )
            return int(cur.lastrowid)

    def get_videos_published_in_last_days(self, days: int = 7) -> list[dict[str, Any]]:
        """Return published YouTube & Facebook videos from the last N days for analytics syncing."""
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM videos
                WHERE platform IN ('youtube', 'facebook')
                  AND platform_video_id NOT LIKE 'dryrun_%'
                  AND datetime(published_at) >= datetime('now', ?)
                ORDER BY published_at DESC
                """,
                (f"-{days} days",),
            ).fetchall()
            return [dict(r) for r in rows]

    def list_videos(self, limit: int = 50) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM videos ORDER BY published_at DESC, id DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return [dict(r) for r in rows]

    def get_videos_for_analytics(self, min_age_hours: int = 24, max_age_hours: int = 72) -> list[dict[str, Any]]:
        """Return published videos within the 24h-72h analytics window (excludes dry-run local records)."""
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM videos
                WHERE platform IN ('youtube', 'facebook')
                  AND platform_video_id NOT LIKE 'dryrun_%'
                  AND datetime(published_at) <= datetime('now', ?)
                  AND datetime(published_at) >= datetime('now', ?)
                ORDER BY published_at DESC
                """,
                (f"-{min_age_hours} hours", f"-{max_age_hours} hours"),
            ).fetchall()
            return [dict(r) for r in rows]

    # ------------------------------------------------------------------
    # 2. analytics_snapshots
    # ------------------------------------------------------------------
    def insert_analytics_snapshot(
        self,
        video_id: int,
        impressions: int,
        ctr: float,
        views: int,
        avg_view_duration_sec: float,
        retention_percent: float,
        likes: int,
        comments: int,
        shares: int,
    ) -> int:
        with self.connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO analytics_snapshots
                    (video_id, impressions, ctr, views, avg_view_duration_sec, retention_percent, likes, comments, shares)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (video_id, impressions, ctr, views, avg_view_duration_sec, retention_percent, likes, comments, shares),
            )
            return int(cur.lastrowid)

    def get_unanalyzed_videos_with_latest_metrics(self, min_age_hours: int = 24) -> list[dict[str, Any]]:
        """Return videos published at least `min_age_hours` ago that have snapshots but no ai_learnings row."""
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT
                    v.id AS video_id,
                    v.platform,
                    v.format,
                    v.topic,
                    v.title,
                    v.hook_text,
                    v.published_at,
                    s.impressions,
                    s.ctr,
                    s.views,
                    s.avg_view_duration_sec,
                    s.retention_percent,
                    s.likes,
                    s.comments,
                    s.shares,
                    s.recorded_at
                FROM videos v
                JOIN analytics_snapshots s
                  ON s.id = (
                      SELECT id FROM analytics_snapshots
                      WHERE video_id = v.id
                      ORDER BY recorded_at DESC, id DESC
                      LIMIT 1
                  )
                LEFT JOIN ai_learnings l ON l.video_id = v.id
                WHERE l.id IS NULL
                  AND datetime(v.published_at) <= datetime('now', ?)
                ORDER BY s.recorded_at DESC
                """,
                (f"-{min_age_hours} hours",),
            ).fetchall()
            return [dict(r) for r in rows]

    def list_analytics_overview(self, limit: int = 50) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT
                    v.id, v.platform, v.format, v.title, v.published_at,
                    s.impressions, s.ctr, s.views, s.avg_view_duration_sec,
                    s.retention_percent, s.likes, s.comments, s.shares, s.recorded_at
                FROM analytics_snapshots s
                JOIN videos v ON v.id = s.video_id
                ORDER BY s.recorded_at DESC, s.id DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
            return [dict(r) for r in rows]

    # ------------------------------------------------------------------
    # 3. ai_learnings
    # ------------------------------------------------------------------
    def insert_learning(
        self,
        video_id: int | None,
        performance_tag: str,
        root_cause: str,
        actionable_rule: str,
        is_active: bool = True,
    ) -> int:
        with self.connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO ai_learnings (video_id, performance_tag, root_cause, actionable_rule, is_active)
                VALUES (?, ?, ?, ?, ?)
                """,
                (video_id, performance_tag.upper(), root_cause, actionable_rule, 1 if is_active else 0),
            )
            return int(cur.lastrowid)

    def get_active_learnings(self, limit: int = 10) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM ai_learnings
                WHERE is_active = 1
                ORDER BY created_at DESC, id DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
            return [dict(r) for r in rows]

    def list_all_learnings(self, limit: int = 100) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM ai_learnings ORDER BY created_at DESC, id DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return [dict(r) for r in rows]

    def set_learning_active(self, learning_id: int, is_active: bool) -> None:
        with self.connect() as conn:
            conn.execute(
                "UPDATE ai_learnings SET is_active = ? WHERE id = ?",
                (1 if is_active else 0, learning_id),
            )

    # ------------------------------------------------------------------
    # 4. viewer_suggestions
    # ------------------------------------------------------------------
    def upsert_viewer_suggestion(
        self,
        platform: str,
        source_comment_id: str,
        author: str,
        raw_comment: str,
        extracted_topic: str,
        priority_score: int = 50,
        status: str = "pending",
    ) -> int | None:
        with self.connect() as conn:
            cur = conn.execute(
                """
                INSERT OR IGNORE INTO viewer_suggestions
                    (platform, source_comment_id, author, raw_comment, extracted_topic, priority_score, status)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (platform, source_comment_id, author, raw_comment, extracted_topic, priority_score, status),
            )
            return int(cur.lastrowid) if cur.lastrowid else None

    def get_pending_suggestions(self, limit: int = 10) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM viewer_suggestions
                WHERE status = 'pending'
                ORDER BY priority_score DESC, created_at DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
            return [dict(r) for r in rows]

    def list_all_suggestions(self, limit: int = 100) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM viewer_suggestions ORDER BY priority_score DESC, created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return [dict(r) for r in rows]

    def update_suggestion_status(self, suggestion_id: int, status: str) -> None:
        with self.connect() as conn:
            conn.execute(
                "UPDATE viewer_suggestions SET status = ? WHERE id = ?",
                (status, suggestion_id),
            )

    # ------------------------------------------------------------------
    # 5. interaction_logs
    # ------------------------------------------------------------------
    def has_replied(self, external_id: str) -> bool:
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

    def list_interactions(self, limit: int = 50) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM interaction_logs WHERE bot_reply NOT IN ('[SKIPPED: SPAM]', '[SKIPPED: SPAM/ABUSIVE]') ORDER BY replied_at DESC, id DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return [dict(r) for r in rows]
