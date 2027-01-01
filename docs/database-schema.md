# Database Schema & Parity

Blip maintains 100% behavioral parity between:
- **PostgreSQL (`asyncpg` + SQLAlchemy 2.0)** — production on Neon Free (`app/db/postgres_repo.py`, DDL in `sql/schema.sql`)
- **SQLite (stdlib `sqlite3`)** — unit tests & local dev (`app/db/sqlite_repo.py`)

Both implement the `TrackerRepository` protocol in `app/db/repository_protocol.py`. All v2 tables are **strictly additive** (no `ALTER TABLE` needed on existing Neon tables).

## Entity Relationship Overview

```mermaid
erDiagram
    users ||--o{ log_entries : logs
    users ||--o{ summary_deliveries : receives
    users ||--o{ habit_goals : sets
    users ||--o{ recurring_rules : schedules
    users ||--o{ user_aliases : defines
    users ||--o{ category_budgets : caps
    users ||--o{ pending_media_logs : confirms
    log_entries ||--o{ entry_tags : tagged

    group_members }o..|| group_entries : "group_chat_id"
    group_entries ||--o{ group_entry_splits : splits
    group_trips ||--o{ group_trip_entries : archives
    group_entries ||--o| group_trip_entries : belongs
    group_settlements }o..|| group_members : "group_chat_id"
    group_summary_deliveries }o..|| group_members : "group_chat_id"
    user_upi_profiles }o..|| group_members : "telegram_user_id"
```

## Table Reference

### Personal / DM Tables
| Table | Purpose | Key Constraints / Indexes |
| --- | --- | --- |
| `users` | Telegram identity, timezone, currency, budgets, digest & nudge prefs | `UNIQUE(telegram_user_id)` |
| `log_entries` | Personal expenses, habits, and income (`kind IN ('expense','habit','income')`) | `FK user_id CASCADE`, `IDX(user_id, occurred_at)` |
| `entry_tags` | Hashtags (`#goa`, `#wedding`) attached to entries | `FK entry_id CASCADE`, `FK user_id CASCADE`, `UNIQUE(entry_id, tag)`, `IDX(user_id, tag)` |
| `summary_deliveries` | Personal Sunday summary idempotency ledger | `UNIQUE(user_id, week_start)` |
| `habit_goals` | Daily/weekly habit targets | `UNIQUE(user_id, item)` |
| `category_budgets` | Per-category weekly/monthly spend limits | `UNIQUE(user_id, category)` |
| `recurring_rules` | Daily/weekly/monthly auto-log rules + `last_run_date` | `FK user_id CASCADE` |
| `user_aliases` | Custom shorthand → category overrides | `UNIQUE(user_id, alias_key)` |
| `pending_media_logs` | Pending receipt/GPay OCR proposals awaiting confirmation | `UNIQUE(token)`, `FK user_id CASCADE` |

### Shared & Group Tables
| Table | Purpose | Key Constraints / Indexes |
| --- | --- | --- |
| `user_upi_profiles` | Member UPI IDs (shared across all groups) | `UNIQUE(telegram_user_id)` |
| `group_members` | Roster per Telegram group (isolated from `users`) | `UNIQUE(group_chat_id, telegram_user_id)` |
| `group_entries` | Group expenses & habits with payer metadata | `IDX(group_chat_id, occurred_at)` |
| `group_entry_splits` | Selective/unequal per-member shares for an expense | `FK group_entry_id CASCADE`, `UNIQUE(group_entry_id, member_tg_id)` |
| `group_settlements` | Recorded `Mark Paid` transfers reducing group debts | `IDX(group_chat_id)` |
| `group_trips` | Active & archived named trips per group | `IDX(group_chat_id)` |
| `group_trip_entries` | Maps archived entries to their `group_trips.id` | `PK(group_entry_id)`, `FK trip_id CASCADE` |
| `group_summary_deliveries` | Group Sunday wrap-up idempotency ledger | `UNIQUE(group_chat_id, week_start)` |

## Notes on Neon & `init_db()`
- `init_db()` calls `Base.metadata.create_all`, which safely creates any missing tables on startup without touching existing data.
- `normalize_asyncpg_url()` (`app/db/url_utils.py`) converts Neon's `postgresql://...&sslmode=require&channel_binding=require` URLs into `postgresql+asyncpg://...&ssl=require` so `asyncpg` connects cleanly.
