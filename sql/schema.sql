-- PostgreSQL schema for Micro-Tracker (matches SQLAlchemy models in app/db/models.py)

CREATE TABLE IF NOT EXISTS users (
    id SERIAL PRIMARY KEY,
    telegram_user_id BIGINT UNIQUE NOT NULL,
    chat_id BIGINT NOT NULL,
    username VARCHAR(128),
    first_name VARCHAR(128),
    timezone VARCHAR(64) NOT NULL DEFAULT 'Asia/Kolkata',
    currency VARCHAR(8) NOT NULL DEFAULT 'INR',
    weekly_budget NUMERIC(12, 2),
    summary_enabled BOOLEAN NOT NULL DEFAULT TRUE,
    summary_hour_local INTEGER NOT NULL DEFAULT 20,
    nudge_enabled BOOLEAN NOT NULL DEFAULT TRUE,
    nudge_hour_local INTEGER NOT NULL DEFAULT 21,
    last_nudge_date DATE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS log_entries (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    kind VARCHAR(16) NOT NULL,
    raw_text TEXT NOT NULL,
    item VARCHAR(64) NOT NULL,
    category VARCHAR(32) NOT NULL,
    amount NUMERIC(12, 2),
    currency VARCHAR(8) NOT NULL DEFAULT 'INR',
    value DOUBLE PRECISION,
    unit VARCHAR(16),
    parser_source VARCHAR(16) NOT NULL DEFAULT 'rule',
    confidence DOUBLE PRECISION NOT NULL DEFAULT 1.0,
    occurred_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS ix_log_entries_user_occurred
    ON log_entries(user_id, occurred_at);

CREATE TABLE IF NOT EXISTS summary_deliveries (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    week_start DATE NOT NULL,
    sent_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_summary_user_week UNIQUE (user_id, week_start)
);

CREATE TABLE IF NOT EXISTS habit_goals (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    item VARCHAR(64) NOT NULL,
    target_value DOUBLE PRECISION NOT NULL,
    period VARCHAR(16) NOT NULL,
    unit VARCHAR(16),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_habit_goals_user_item UNIQUE (user_id, item)
);

CREATE TABLE IF NOT EXISTS recurring_rules (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    kind VARCHAR(16) NOT NULL,
    item VARCHAR(64) NOT NULL,
    category VARCHAR(32) NOT NULL,
    cadence VARCHAR(16) NOT NULL,
    amount NUMERIC(12, 2),
    currency VARCHAR(8) NOT NULL DEFAULT 'INR',
    value DOUBLE PRECISION,
    unit VARCHAR(16),
    day_of_month INTEGER,
    day_of_week INTEGER,
    active BOOLEAN NOT NULL DEFAULT TRUE,
    last_run_date DATE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS user_aliases (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    alias_key VARCHAR(64) NOT NULL,
    category VARCHAR(32) NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_user_aliases_user_key UNIQUE (user_id, alias_key)
);

CREATE TABLE IF NOT EXISTS group_members (
    id SERIAL PRIMARY KEY,
    group_chat_id BIGINT NOT NULL,
    telegram_user_id BIGINT NOT NULL,
    display_name VARCHAR(128) NOT NULL,
    joined_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_group_member UNIQUE (group_chat_id, telegram_user_id)
);

CREATE INDEX IF NOT EXISTS ix_group_members_chat
    ON group_members(group_chat_id);

CREATE TABLE IF NOT EXISTS group_entries (
    id SERIAL PRIMARY KEY,
    group_chat_id BIGINT NOT NULL,
    group_title VARCHAR(128),
    paid_by_tg_id BIGINT NOT NULL,
    paid_by_name VARCHAR(128) NOT NULL,
    kind VARCHAR(16) NOT NULL,
    raw_text TEXT NOT NULL,
    item VARCHAR(64) NOT NULL,
    category VARCHAR(32) NOT NULL,
    amount NUMERIC(12, 2),
    currency VARCHAR(8) NOT NULL DEFAULT 'INR',
    value DOUBLE PRECISION,
    unit VARCHAR(16),
    occurred_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS ix_group_entries_chat_occurred
    ON group_entries(group_chat_id, occurred_at);
