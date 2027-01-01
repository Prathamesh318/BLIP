# Architecture & System Overview

Blip is a single-service Python 3.12 + FastAPI application that serves:
1. The **Telegram Bot** (webhook in production on Render, long-polling locally)
2. The **Public Landing Page** (`/`) and live parse preview (`/api/v1/parse`)
3. The **Telegram Mini App** (`/miniapp`) for both personal and group dashboards
4. Utility web views: **UPI Checkout** (`/pay`) and **Blip Wrapped Card** (`/wrapped`)
5. **Background Schedulers** (recurring auto-logs, evening nudges, Sunday personal & group recaps)

## System Topology

```mermaid
flowchart LR
    User["Telegram User\n(DM or Group)"] <-->|"Messages, Voice,\nPhotos, Callbacks"| TG["Telegram Bot API"]
    User <-->|"Mini App WebView\n(initData HMAC)"| FastAPI["FastAPI App\n(Render Free)"]
    User <-->|"Browser\n(/, /pay, /wrapped)"| FastAPI
    TG <-->|"HTTPS Webhook\n(secret_token) or Polling"| FastAPI
    FastAPI <-->|"SQLAlchemy Async\n(asyncpg)"| DB["Neon PostgreSQL\n(SQLite in tests)"]
    FastAPI -.->|"Optional fallback /\nOCR / Audio"| LLM["OpenRouter / OpenAI\nor Gemini API"]
```

## Runtime Modes

| Mode | Where | How updates arrive | Webhook secret |
| --- | --- | --- | --- |
| `webhook` | Production (Render) | Telegram POSTs to `/webhook/telegram` | Normalized via `normalize_webhook_secret()` (SHA-256 hex if Render generates base64 chars like `=`, `+`, `/`) |
| `polling` | Local dev / Docker | `getUpdates` long-poll loop in `app/main.py` | Clears any existing webhook on startup |
| `disabled` | Testing / API-only | No polling or webhook registration | N/A |

On startup (`lifespan` in `app/main.py`):
1. Initializes the database (`init_db()` runs `Base.metadata.create_all` — strictly additive, safe on live Neon).
2. Builds `LLMFallbackParser`, `HybridParser`, `MediaParser`, `TelegramBotClient`, and `TrackerBotHandler`.
3. Fetches bot profile via `getMe` (or uses `BOT_PUBLIC_USERNAME` / `BOT_DISPLAY_NAME`) and passes `@bot_username` to `GroupBotHandler`.
4. Starts the single asyncio scheduler loop (`_sunday_scheduler_loop`).
5. Registers Telegram webhook + sets the chat menu button (`Dashboard` → `https://<host>/miniapp`).

## Directory & Module Map

```text
app/
├── main.py                  # FastAPI factory, lifespan, polling loop, scheduler loop
├── config.py                # Pydantic Settings (.env / environment variables)
├── domain/models.py         # Pure dataclasses (UserProfile, LogEntry, GroupEntry, ...)
├── db/
│   ├── models.py            # SQLAlchemy 2.0 ORM tables (17 tables)
│   ├── repository_protocol.py  # TrackerRepository async Protocol
│   ├── postgres_repo.py     # Neon / PostgreSQL implementation (asyncpg)
│   ├── sqlite_repo.py       # Stdlib SQLite implementation (unit tests & local dev)
│   └── url_utils.py         # normalize_asyncpg_url() for Neon SSL/channel_binding URLs
├── parser/
│   ├── categories.py        # Expense keywords & habit unit specs
│   ├── rules.py             # Deterministic parser (expenses, habits, income)
│   ├── dates.py             # Relative date extraction ("yesterday", "mon", ...)
│   ├── tags.py              # Hashtag extraction (#goa, #wedding)
│   ├── llm.py               # Optional LLM fallback (handles :free/openrouter/free)
│   ├── hybrid.py            # Deterministic first, LLM fallback only when needed
│   └── media.py             # Optional receipt/GPay OCR & voice transcription
├── currency/converter.py    # Offline-safe FX conversion anchored to INR
├── payments/upi.py          # UPI URI builder, validator, pure-Python QR SVG/PNG encoder
├── query/service.py         # Plain-English Q&A (spend, #tags, income, comparisons)
├── summary/
│   ├── service.py           # Weekly/monthly summaries, FX rollups, today view, streaks
│   ├── coach.py             # Concise weekly/monthly coach insight generator
│   └── export.py            # Personal CSV (with tags) & group CSV exporters
├── scheduler/
│   ├── recurring_job.py     # Daily/weekly/monthly fixed auto-logs
│   ├── nudge_job.py         # Gentle evening reminder (only if nothing logged today)
│   ├── sunday_job.py        # Personal Sunday weekly recap
│   └── group_summary_job.py # Group Sunday weekly wrap-up
├── bot/
│   ├── telegram_client.py   # Async Telegram API client (httpx + urllib fallback)
│   ├── delivery.py          # Sends BotReply via message/edit/document/photo/callback
│   ├── handler.py           # Private DM router, callbacks, voice/photo, budgets, /quick
│   └── group_handler.py     # Group/supergroup router, splits, UPI QR, Mark Paid, trips
├── miniapp/
│   ├── auth.py              # Telegram initData HMAC-SHA256 verification
│   └── service.py           # Personal & Group Mini App JSON payload builders
├── api/
│   ├── routes.py            # /, /health, /webhook/telegram, /api/v1/public/info, /api/v1/parse, admin
│   ├── miniapp_routes.py    # /miniapp & all /api/v1/miniapp/* endpoints
│   └── pay_routes.py        # /pay, /wrapped, /api/v1/pay/qr.svg
└── web/
    ├── index.html, styles.css, app.js        # User-facing landing page & live demo
    ├── miniapp.html, miniapp.css, miniapp.js # Telegram Mini App (Overview, Logs, Goals, Groups)
    ├── pay.html                              # Mobile UPI checkout page (GPay / PhonePe / QR)
    └── wrapped.html                          # Shareable Retina <canvas> Blip Wrapped card
```

## Privacy & Isolation Guarantees
- **DM vs Group isolation:** Group updates (`chat.type in {"group", "supergroup"}` or `chat_id < 0`) route strictly to `GroupBotHandler`. They never create or overwrite a user's private `users.chat_id` and never read private `log_entries`.
- **Group Mini App access guard:** Every `/api/v1/miniapp/groups/{group_chat_id}*` endpoint verifies the caller's `telegram_user_id` via HMAC-verified `initData` and rejects non-members with `403 Forbidden`.
- **Owner-only mutations:** Personal edits/deletes check `user_id`; group undo/delete checks `paid_by_tg_id == actor_tg_id`.
- **Public endpoints expose zero PII:** `/`, `/health`, and `/api/v1/public/info` expose only aggregate user/entry counts and bot display metadata.
- **Account deletion:** `/deletedata` requires inline confirmation (`delme:confirm`) and cascades deletion across `log_entries`, `entry_tags`, `habit_goals`, `category_budgets`, `recurring_rules`, `user_aliases`, `pending_media_logs`, and `summary_deliveries`.
