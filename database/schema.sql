-- Autonomous Self-Learning AI Video & Growth Engine SQLite Schema
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS videos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    platform TEXT NOT NULL,                 -- 'youtube' | 'facebook' | 'local'
    platform_video_id TEXT NOT NULL,
    format TEXT NOT NULL,                   -- 'short' | 'long'
    topic TEXT NOT NULL,
    title TEXT NOT NULL,
    hook_text TEXT NOT NULL DEFAULT '',
    file_path TEXT NOT NULL,
    published_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_videos_platform ON videos(platform, published_at DESC);

CREATE TABLE IF NOT EXISTS analytics_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    video_id INTEGER NOT NULL,
    impressions INTEGER NOT NULL DEFAULT 0,
    ctr REAL NOT NULL DEFAULT 0.0,
    views INTEGER NOT NULL DEFAULT 0,
    avg_view_duration_sec REAL NOT NULL DEFAULT 0.0,
    retention_percent REAL NOT NULL DEFAULT 0.0,
    likes INTEGER NOT NULL DEFAULT 0,
    comments INTEGER NOT NULL DEFAULT 0,
    shares INTEGER NOT NULL DEFAULT 0,
    recorded_at TEXT NOT NULL DEFAULT (datetime('now')),
    FOREIGN KEY (video_id) REFERENCES videos(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_snapshots_video ON analytics_snapshots(video_id, recorded_at DESC);

CREATE TABLE IF NOT EXISTS ai_learnings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    video_id INTEGER,
    performance_tag TEXT NOT NULL,          -- 'WIN' | 'FAIL' | 'NEUTRAL'
    root_cause TEXT NOT NULL,
    actionable_rule TEXT NOT NULL,
    is_active INTEGER NOT NULL DEFAULT 1,   -- 1 = active, 0 = disabled
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    FOREIGN KEY (video_id) REFERENCES videos(id) ON DELETE SET NULL
);

CREATE INDEX IF NOT EXISTS idx_learnings_active ON ai_learnings(is_active, created_at DESC);

CREATE TABLE IF NOT EXISTS viewer_suggestions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    platform TEXT NOT NULL,                 -- 'youtube' | 'facebook'
    source_comment_id TEXT NOT NULL UNIQUE,
    author TEXT NOT NULL DEFAULT 'Viewer',
    raw_comment TEXT NOT NULL,
    extracted_topic TEXT NOT NULL,
    priority_score INTEGER NOT NULL DEFAULT 50,
    status TEXT NOT NULL DEFAULT 'pending', -- 'pending' | 'used' | 'rejected'
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_suggestions_status ON viewer_suggestions(status, priority_score DESC);

CREATE TABLE IF NOT EXISTS interaction_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    platform TEXT NOT NULL,                 -- 'youtube' | 'facebook'
    interaction_type TEXT NOT NULL,         -- 'comment' | 'dm'
    external_id TEXT NOT NULL UNIQUE,
    user_text TEXT NOT NULL,
    bot_reply TEXT NOT NULL,
    replied_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_interactions_ext ON interaction_logs(platform, external_id);
