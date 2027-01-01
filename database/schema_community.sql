-- Community Management & Viewer Suggestion Miner Schema (video_brain.db)
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS interaction_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    platform TEXT NOT NULL,                 -- 'youtube' | 'facebook'
    interaction_type TEXT NOT NULL,         -- 'comment' | 'dm'
    external_id TEXT NOT NULL UNIQUE,
    user_text TEXT NOT NULL,
    bot_reply TEXT NOT NULL,
    replied_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_comm_interaction_ext
    ON interaction_logs(platform, external_id);

CREATE TABLE IF NOT EXISTS viewer_suggestions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    platform TEXT NOT NULL,                 -- 'youtube' | 'facebook'
    source_comment_id TEXT NOT NULL UNIQUE,
    author TEXT NOT NULL DEFAULT 'Viewer',
    raw_comment TEXT NOT NULL,
    extracted_topic TEXT NOT NULL,
    priority_score INTEGER NOT NULL DEFAULT 5, -- 1 to 10
    status TEXT NOT NULL DEFAULT 'pending',    -- 'pending' | 'used' | 'rejected'
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_comm_suggestions_pending
    ON viewer_suggestions(status, priority_score DESC, created_at DESC);

-- Processing leases can expire. A dispatch with unknown outcome must never be replayed.
CREATE TABLE IF NOT EXISTS fb_reply_claims (
    external_id TEXT PRIMARY KEY,
    owner TEXT NOT NULL,
    phase TEXT NOT NULL CHECK(phase IN ('preparing','dispatching','review')),
    updated INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS fb_poll_progress (
    edge TEXT PRIMARY KEY,
    cursor TEXT NOT NULL
);
