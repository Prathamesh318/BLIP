# Communication Flows & Behavior

This document traces how messages, callbacks, media, web requests, and scheduled jobs flow through Blip.

---

## 1. Incoming Telegram Update Routing

Every Telegram update enters either `POST /webhook/telegram` (with `X-Telegram-Bot-Api-Secret-Token` validation) or the long-polling loop in `app/main.py`, then calls `TrackerBotHandler.handle_update(update)`.

```mermaid
flowchart TD
    U["Telegram Update"] --> T{"callback_query?"}
    T -->|"Yes"| CBG{"Group chat OR prefix\ngrpundo:/grpreset:/grppaid:/grpqr:?"}
    CBG -->|"Yes"| GHC["GroupBotHandler.handle_group_callback"]
    CBG -->|"No"| DMC["TrackerBotHandler._handle_callback_query"]

    T -->|"No (message)"| MG{"group/supergroup OR\nchat.id < 0?"}
    MG -->|"Yes"| GHM["GroupBotHandler.handle_group_message"]
    MG -->|"No (private DM)"| MEDIA{"voice / audio / photo /\nimage document?"}
    MEDIA -->|"Voice/Audio"| VM["_handle_voice_message"]
    MEDIA -->|"Photo/Image"| PM["_handle_photo_message"]
    MEDIA -->|"Text"| CMD{"Starts with '/'?"}
    CMD -->|"Yes"| HC["_handle_command"]
    CMD -->|"No"| HL["_handle_log_message"]
```

Responses are returned as a `BotReply` dataclass and dispatched by `deliver_bot_reply()` in `app/bot/delivery.py` in this priority order:
1. `answerCallbackQuery` (always sent first if `callback_query_id` is set, clearing Telegram's button spinner)
2. `sendPhoto` (if `photo_bytes` is set — e.g., UPI QR PNG)
3. `sendDocument` (if `document_bytes` is set — e.g., CSV export)
4. `editMessageText` (if `edit_message_id` is set — in-place edits for undo, category picker, confirm/cancel, `Mark Paid`)
5. `sendMessage` (default text reply with optional `reply_markup`)

---

## 2. Private DM Text Logging Flow

```mermaid
sequenceDiagram
    actor User
    participant TG as Telegram
    participant H as TrackerBotHandler
    participant Q as Query Service
    participant P as HybridParser
    participant DB as Repository

    User->>TG: "yesterday dinner $12 #goa"
    TG->>H: update.message
    H->>DB: upsert_user(tg_id, chat_id)
    H->>Q: answer_natural_query(text)
    Q-->>H: None (not a question)
    H->>H: extract_tags() -> "#goa"
    H->>H: extract_relative_date() -> "yesterday"
    H->>P: parse("dinner $12")
    P-->>H: [ParsedEntry(expense, food, 12 USD)]
    H->>DB: list_user_aliases() -> apply overrides
    H->>DB: check weekly_budget & category_budgets (FX converted)
    H->>DB: create_entries() + add_entry_tags()
    H-->>TG: "Logged #42 (yesterday): dinner · $12 (food) ≈ ₹1,008 [#goa]" + [↩ Undo] [🏷 Category] [📅 Today]
```

**Important behaviors:**
- **Plain-English Q&A runs BEFORE logging.** Questions like *"how much did I spend on food this month?"*, *"how much did I spend on #goa?"*, *"last 5 expenses"*, *"what is my income this month?"*, or *"compare this month vs last month"* return an immediate answer without inserting a row.
- **Income detection** (`salary 60000`, `freelance 5000`, `refund 450`, `received 2000 from rohan`) stores `kind="income"`, `category="income"`.
- **Multi-currency rollups:** Entries keep their original currency (`USD`, `EUR`, etc.); totals, budgets, and alerts convert into `user.currency` using `app/currency/converter.py`.
- **Threshold alerts only fire when crossing** 80% or 100% (`prev_pct < threshold <= new_pct`), avoiding alert spam on every subsequent expense.
- **One-tap category fix:** Tapping `🏷 Category` edits the message in place (`catmenu:<id>` → `setcat:<id>:<cat>`), and after updating offers `Always <item> → <cat>` (`mkalias:<id>:<cat>`) to save a persistent alias.

---

## 3. Voice Note & GPay/Receipt Screenshot OCR Flow

```mermaid
sequenceDiagram
    actor User
    participant TG as Telegram
    participant H as TrackerBotHandler
    participant M as MediaParser
    participant DB as Repository

    alt Photo / GPay screenshot
        User->>TG: sends screenshot
        TG->>H: message.photo (largest resolution)
        H->>TG: getFile + download bytes
        H->>M: extract_receipt_entry(image_bytes)
        M-->>H: ParsedEntry(Swiggy, ₹420, food)
        H->>DB: save_pending_media_log(token)
        H-->>TG: "Found: Swiggy ₹420 (food)" + [✅ Log it] [✕ Skip]
        User->>TG: taps "✅ Log it" (ocrlog:<token>)
        H->>DB: create_entries() + delete_pending_media_log()
        H-->>TG: "Logged #43 (from receipt): ..."
    else Voice Note
        User->>TG: sends voice note
        TG->>H: message.voice
        H->>TG: getFile + download audio bytes
        H->>M: transcribe_voice_note(audio_bytes)
        M-->>H: "auto 140 and lunch 250"
        H->>H: _handle_log_message(transcript)
        H-->>TG: '🎤 "auto 140 and lunch 250"\nLogged ...'
    end
```

- Proposals are persisted in `pending_media_logs` so confirmation buttons keep working even across server restarts/redeploys.
- If `LLM_API_KEY` is missing or the selected provider/model doesn't support audio/vision, Blip replies cleanly without throwing errors.

---

## 4. Group Mode Flows

### Chatter Filtering & Roster
1. Every group message first calls `repo.upsert_group_member(group_chat_id, tg_user_id, sender_name)` — never touching `users.chat_id`.
2. Slash commands targeting a **different** bot (`/today@other_bot`) are ignored.
3. Plain text is processed **only** if it contains `@<bot_username>` or replies to a bot message. Regular conversation is silently ignored.

### Selective Splits, UPI Pay Links, QR & Mark Paid

```mermaid
sequenceDiagram
    actor Asha
    actor Rohan
    participant Group as Telegram Group
    participant GH as GroupBotHandler
    participant Pay as /pay & qr.svg
    participant DB as Repository

    Asha->>Group: /upi asha@okicici
    GH->>DB: upsert_upi_profile(Asha, asha@okicici)
    Asha->>Group: /log dinner 1200 @asha @rohan
    GH->>DB: create_group_entries() + save_group_entry_splits(600 each)
    Rohan->>Group: /split
    GH->>DB: compute_group_transfer_details(members, active_entries, settlements, splits)
    GH-->>Group: Balances + [💸 Pay Asha] [📷 QR] [✅ Paid (Rohan→Asha)]
    alt Tap 📷 QR
        Rohan->>Group: grpqr:<AshaID>:600.00
        GH->>GH: render_qr_png("upi://pay?...") (pure Python)
        GH-->>Group: sendPhoto(blip-upi-qr.png)
    else Tap 💸 Pay Asha
        Rohan->>Pay: GET /pay?pa=asha@okicici&pn=Asha&am=600&cu=INR
        Pay-->>Rohan: GPay / PhonePe deep links + inline SVG QR
    else Tap ✅ Paid
        Rohan->>Group: grppaid:<RohanID>:<AshaID>:600.00
        GH->>DB: create_group_settlement()
        GH-->>Group: Edits message with updated settled balances
    end
```

### Trips & Archiving
- `/newtrip <name>` assigns all currently active (unarchived) group entries to the old `group_trips` row, marks it `is_active = false`, and creates a new active trip.
- `/split` and the Mini App **Groups** tab only aggregate entries belonging to the active trip (legacy unassigned entries remain active until archived).
- `/trips` displays totals and entry counts for both the active trip and all archived trips.

---

## 5. Telegram Mini App Authentication & API Flow

```mermaid
sequenceDiagram
    actor User
    participant WA as Mini App WebView
    participant API as miniapp_routes.py
    participant Auth as miniapp/auth.py
    participant DB as Repository

    User->>WA: Opens Dashboard (DM menu or t.me/<bot>?startapp=grp_<id>)
    WA->>WA: Reads window.Telegram.WebApp.initData & start_param
    WA->>API: GET /api/v1/miniapp/dashboard?range=month&month=2027-01<br/>Header: X-Telegram-Init-Data
    API->>Auth: verify_telegram_init_data(init_data, BOT_TOKEN)
    Auth->>Auth: HMAC-SHA256("WebAppData", token) & check auth_date (<24h)
    Auth-->>API: VerifiedWebAppUser(tg_id, first_name, username)
    API->>DB: Load summary, 30-day heatmap, goals, category budgets, top tags, entries
    API-->>WA: JSON Dashboard Payload
```

- **Group tab deep-linking:** Telegram forbids `web_app` inline buttons inside groups. `/dashboard` inside a group sends a `url` button: `https://t.me/<bot_username>?startapp=grp_<group_chat_id>`. When opened, `miniapp.js` detects `start_param` starting with `grp_`, switches directly to the **Groups** tab, and selects that group.
- **No-leak authorization:** Group endpoints (`/groups/{id}`, `/groups/{id}/entries`, `/groups/{id}/settle`) verify membership in `group_members` (`403` otherwise); deletes require `paid_by_tg_id == verified.telegram_user_id`.

---

## 6. Background Schedulers & Idempotency

`_sunday_scheduler_loop` in `app/main.py` wakes every `SUMMARY_CHECK_INTERVAL_SECONDS` (default 900s = 15 min) and runs four idempotent jobs:

| Job | Module | Trigger Condition | Idempotency Key |
| --- | --- | --- | --- |
| Recurring auto-logs | `app/scheduler/recurring_job.py` | Due daily/weekly/monthly in user's local timezone | `recurring_rules.last_run_date` |
| Evening nudge | `app/scheduler/nudge_job.py` | `local_hour >= user.nudge_hour_local` AND nothing logged today | `users.last_nudge_date` |
| Personal Sunday summary | `app/scheduler/sunday_job.py` | Sunday (`weekday == 6`) AND `local_hour >= user.summary_hour_local` | `summary_deliveries (user_id, week_start)` |
| Group Sunday wrap-up | `app/scheduler/group_summary_job.py` | Sunday (`weekday == 6`) AND `local_hour >= 20` AND active group has logs that week | `group_summary_deliveries (group_chat_id, week_start)` |

On Render Free (which can spin down on inactivity), jobs catch up automatically on the next wake-up and never send duplicate summaries for the same day/week.
