# Micro-Tracker (Telegram + FastAPI + PostgreSQL)

Zero-friction habit & expense logging directly inside Telegram. Text quick notes like `"auto 140"`, `"gym 45m"`, or `"walk 5200"`—the backend parses, categorizes, stores them in PostgreSQL, and sends a crisp Sunday summary of spending and consistency.

## Features

- **Hybrid Natural-Language Parser** (`app/parser/`):
  - **Deterministic first (<1 ms)**: Handles expenses (`auto 140`, `$12.50 coffee`, `spent 300 on dinner`), duration/count habits (`gym 45m`, `walk 5200`, `sleep 7.5h`, `read 25 pages`, `meditated`), and multi-entry notes (`auto 140\ngym 45m, coffee 120`).
  - **Optional LLM fallback**: Set `LLM_PROVIDER=openai` or `gemini` with `LLM_API_KEY` to parse conversational phrasing (`"grabbed biryani with friends for two eighty"`).
- **Telegram Bot** (`app/bot/`):
  - Supports **Long Polling** (`TELEGRAM_MODE=polling`, easiest locally) and **Webhooks** (`TELEGRAM_MODE=webhook` at `POST /webhooks/telegram`).
  - Slash commands: `/today`, `/week`, `/undo`, `/delete <id>`, `/budget <amount|off>`, `/currency <code>`, `/tz <Area/City>`, `/digest <on|off>`.
- **Crisp Sunday Summary & Idempotent Scheduler** (`app/summary/`, `app/scheduler/`):
  - Automatically dispatches once per week on Sunday at 20:00 in each user's local timezone, tracked in `summary_deliveries`.
- **PostgreSQL + SQLAlchemy 2.0 Async** (`app/db/`, `sql/schema.sql`), plus a zero-dependency SQLite adapter (`sqlite:///./tracker.db`) for local testing.

## Quick Start (Docker Compose)

1. Copy `.env.example` to `.env` and add your bot token from `@BotFather`:
   ```bash
   cp .env.example .env
   ```
2. Start PostgreSQL + the FastAPI backend:
   ```bash
   docker compose up --build
   ```
3. Health & parser preview:
   ```bash
   curl http://localhost:3108/health
   curl -X POST http://localhost:3108/api/v1/parse \
     -H "Content-Type: application/json" \
     -d '{"text": "auto 140\ngym 45m\nwalk 5200"}'
   ```

## Local Development (Python)

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"

# Run against local SQLite or PostgreSQL
DATABASE_URL=sqlite:///./tracker.db uvicorn app.main:app --port 3108 --reload
```

## Running Tests

```bash
python3 -m unittest discover -s tests -v
```
# BLIP
