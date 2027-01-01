# Blip Documentation

Welcome to the technical and behavioral documentation for **Blip** — the zero-friction Telegram habit, expense, income, and group-split tracker.

## Contents

1. **[Architecture & System Overview](architecture.md)**
   - High-level topology (Telegram ↔ FastAPI on Render ↔ Neon PostgreSQL + optional LLM/Vision/Audio)
   - Module layout & responsibility map
   - Runtime modes (`webhook` on Render vs `polling` locally)
   - Privacy & DM/Group isolation model
2. **[Communication Flows & Behavior](communication-flows.md)**
   - Private DM text logging pipeline (tags, dates, Q&A, rules/LLM, aliases, FX, budgets, inline callbacks)
   - Voice note & receipt/GPay screenshot OCR flow
   - Plain-English Q&A routing & precedence
   - Group Mode flows (chatter filtering, selective `@member` splits, UPI QR, `Mark Paid`, trips, exports)
   - Telegram Mini App auth (`initData` HMAC-SHA256) & API flows (Personal + Groups tabs)
   - UPI checkout (`/pay`), pure-Python QR generation, & Blip Wrapped (`/wrapped`)
   - Background schedulers & idempotency guarantees
3. **[Commands, Callbacks & HTTP API Reference](commands-and-api.md)**
   - Private DM Telegram commands
   - Group Telegram commands
   - Inline callback prefixes & ownership checks
   - All FastAPI HTTP endpoints & auth requirements
4. **[Database Schema & Parity](database-schema.md)**
   - Entity-relationship diagram of all 17 tables
   - Table-by-table column notes, constraints, and indexes
   - PostgreSQL (`asyncpg`) vs SQLite (`:memory:` / local) parity strategy

## Related Rules
- **Backend + Frontend parity:** Whenever backend features or fields are added/changed, keep both the landing page (`app/web/index.html`, `styles.css`, `app.js`) and the Telegram Mini App (`app/web/miniapp.{html,css,js}`) in sync.
- **No developer jargon on public marketing UI:** Keep `app/web/index.html` strictly user-oriented and honest about cloud database storage.
