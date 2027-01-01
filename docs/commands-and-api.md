# Commands, Callbacks & HTTP API Reference

## Private DM Commands

| Command | Behavior |
| --- | --- |
| `/start`, `/help` | Shows quick-start examples and command list |
| `/dashboard` *(or `/app`)* | Sends inline `web_app` button opening `/miniapp` |
| `/quick` | Shows top 3 most-frequent logged items as one-tap `qlog:` buttons |
| `/today` | Today's spending, income, habits, and active multi-day streaks (`🔥`) |
| `/week` *(or `/summary`)* | Current Mon–Sun summary with budget progress, income/savings, goals, and coach tip |
| `/month` *(or `/monthly`)* | Current month recap with MoM comparison, income/savings, goals, and coach tip |
| `/wrapped` | Monthly Wrapped text card + link to downloadable PNG canvas card (`/wrapped`) |
| `/goal <item> <target>/(wk\|day)` | Upserts weekly (`gym 4x/wk`) or daily (`walk 7000/day`) habit goal; `/goal off <item>` removes |
| `/recurring <spec>` | Auto-logs fixed items (`rent 18000 on 1st`, `spotify 119 monthly`, `gym 45m daily`); `/recurring off <id>` removes |
| `/alias <key> -> <cat>` | Maps personal shorthand (`canteen -> food`); `/alias off <key>` removes |
| `/budget [amount\|off]` | Overall weekly spending budget |
| `/budget <cat> <amt\|off> [week\|month]` | Per-category spending cap with 80%/100% alerts |
| `/upi <name@bank>` | Saves UPI ID (shared across all groups for `/split` Pay/QR links) |
| `/export` | Sends UTF-8 CSV (BOM for Excel) including `#tags` column |
| `/undo` | Deletes the most recent personal log entry |
| `/delete <id>` | Deletes a specific personal entry by ID |
| `/currency <code>` | Sets home currency (`INR`, `USD`, `EUR`, `GBP`, ...) |
| `/tz <Area/City>` | Sets IANA timezone (e.g., `Asia/Kolkata`, `America/New_York`) |
| `/nudge <on\|off\|0-23>` | Enables/pauses or changes hour of gentle evening reminder |
| `/digest <on\|off>` | Toggles Sunday weekly summary |
| `/deletedata` | Prompts confirmation (`delme:confirm` / `delme:cancel`) to permanently erase user + all personal data |

---

## Group Commands

| Command | Behavior |
| --- | --- |
| `/start`, `/help`, `/group` | Shows Group Mode quick reference |
| `/dashboard` *(or `/app`)* | Sends `https://t.me/<bot>?startapp=grp_<group_chat_id>` deep link |
| `/join` | Adds sender to group roster (`group_members`) |
| `/upi <name@bank>` | Saves sender's UPI ID for Pay & QR buttons in `/split` |
| `/log <note>` | Logs expense/habit under sender. Add `@name1 @name2` for selective split |
| `/today` | Today's group expenses & habit logs |
| `/split` *(or `/settle`, `/balances`)* | Shows total, per-person average, balances, minimum transfers, Pay URL, QR PNG, and Mark Paid buttons |
| `/leaderboard` *(or `/board`, `/streaks`)* | Weekly Mon–Sun habit ranking (🥇🥈🥉) |
| `/exportgroup` | Sends downloadable group CSV |
| `/newtrip <name>` | Archives current active trip logs and starts a fresh trip |
| `/trips` | Lists active and archived trips with totals & entry counts |
| `/undo` | Removes sender's own most recent group entry |
| `/resetgroup` | Prompts confirmation (`grpreset:confirm` / `grpreset:cancel`) to clear group entries |

---

## Inline Callback Prefixes

| Prefix | Scope | Owner / Guard | Action |
| --- | --- | --- | --- |
| `undo:<ids>` | DM | `user_id` | Deletes logged personal entries |
| `view:today` | DM | `user_id` | Sends today's snapshot + streaks |
| `catmenu:<id>` / `catback:<id>` | DM | `user_id` | Opens/closes 8-category picker |
| `setcat:<id>:<cat>` | DM | `user_id` | Updates entry category & offers alias button |
| `mkalias:<id>:<cat>` | DM | `user_id` | Saves permanent `item -> cat` alias |
| `ocrlog:<token>` / `ocrskip:<token>` | DM | `user_id` | Confirms or discards pending receipt OCR entry |
| `qlog:<item>:<kind>:<num>:<extra>` | DM | `user_id` | Logs a `/quick` repeat shortcut |
| `delme:confirm` / `delme:cancel` | DM | `user_id` | Permanently deletes account or cancels |
| `grpundo:<ids>` | Group | `paid_by_tg_id` | Owner-only undo of group entry |
| `grpqr:<to_uid>:<amt>` | Group | Member | Sends pure-Python UPI QR PNG (`sendPhoto`) |
| `grppaid:<from>:<to>:<amt>` | Group | Member | Records settlement & refreshes `/split` message |
| `grpreset:confirm` / `grpreset:cancel` | Group | Group chat | Clears all group entries or cancels |

---

## HTTP API Endpoints

### Public & Webhook (`app/api/routes.py`)
| Method | Path | Auth | Purpose |
| --- | --- | --- | --- |
| `GET` | `/` | None | Public landing page (`index.html`) |
| `GET` | `/health` | None | Health check (`200 OK`) |
| `GET` | `/api/v1/public/info` | None | Bot name/handle, Telegram URL, aggregate counts, DB status |
| `POST` | `/api/v1/parse` | None | Live parse preview for landing-page demo |
| `POST` | `/webhook/telegram` | `X-Telegram-Bot-Api-Secret-Token` | Telegram Bot API webhook receiver |
| `POST` | `/api/v1/admin/run-jobs` | `X-Admin-Key` (`ADMIN_API_KEY`) | Manual trigger for scheduler jobs |

### Mini App (`app/api/miniapp_routes.py`)
All `/api/v1/miniapp/*` endpoints require header `X-Telegram-Init-Data` verified via HMAC-SHA256.

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/miniapp` | Serves `miniapp.html` |
| `GET` | `/api/v1/miniapp/dashboard?range=month\|week&month=YYYY-MM` | Personal summary, income, coach tip, 30-day heatmap, goals, category budgets, top tags, recent logs |
| `GET` | `/api/v1/miniapp/export` | Downloads personal CSV with tags |
| `POST` | `/api/v1/miniapp/entries` | Quick-add entry (`#tags`, dates, income, aliases supported) |
| `PATCH` | `/api/v1/miniapp/entries/{entry_id}` | Edit own entry |
| `DELETE` | `/api/v1/miniapp/entries/{entry_id}` | Delete own entry |
| `POST` | `/api/v1/miniapp/goals` | Upsert habit goal |
| `DELETE` | `/api/v1/miniapp/goals/{item}` | Delete habit goal |
| `POST` | `/api/v1/miniapp/category-budgets` | Upsert category budget (`week` or `month`) |
| `DELETE` | `/api/v1/miniapp/category-budgets/{category}` | Delete category budget |
| `GET` | `/api/v1/miniapp/groups` | Lists groups the verified user belongs to |
| `GET` | `/api/v1/miniapp/groups/{group_chat_id}` | Group split, UPI IDs, categories, leaderboard, activity (`403` if non-member) |
| `POST` | `/api/v1/miniapp/groups/{group_chat_id}/entries` | Quick-add group entry (`403` if non-member) |
| `DELETE` | `/api/v1/miniapp/groups/{group_chat_id}/entries/{entry_id}` | Owner-only delete |
| `POST` | `/api/v1/miniapp/groups/{group_chat_id}/settle` | Records `Mark Paid` settlement (`403` if non-member) |

### Utility Pages (`app/api/pay_routes.py`)
| Method | Path | Auth | Purpose |
| --- | --- | --- | --- |
| `GET` | `/pay` | None | Mobile UPI checkout page (GPay, PhonePe, generic UPI, QR) |
| `GET` | `/api/v1/pay/qr.svg?pa=...&pn=...&am=...&cu=...&tn=...` | None | Pure-Python crisp SVG QR code for UPI URI |
| `GET` | `/wrapped` | None | Shareable Retina `<canvas>` Blip Wrapped card with PNG download |
