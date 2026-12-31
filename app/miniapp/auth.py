from __future__ import annotations

import hashlib
import hmac
import json
import time
from dataclasses import dataclass
from urllib.parse import parse_qsl


@dataclass(slots=True)
class VerifiedWebAppUser:
    telegram_user_id: int
    first_name: str | None = None
    username: str | None = None
    auth_date: int = 0


def verify_telegram_init_data(
    init_data: str,
    bot_token: str,
    max_age_seconds: int = 86400,
    now_ts: int | None = None,
) -> VerifiedWebAppUser | None:
    """Verify Telegram Mini App initData using HMAC-SHA256 per Bot API spec.

    https://core.telegram.org/bots/webapps#validating-data-received-via-the-mini-app
    """
    raw = (init_data or "").strip()
    token = (bot_token or "").strip()
    if not raw or not token:
        return None

    pairs = parse_qsl(raw, keep_blank_values=True)
    if not pairs:
        return None

    data_map: dict[str, str] = {}
    received_hash = ""
    for k, v in pairs:
        if k == "hash":
            received_hash = v
        else:
            data_map[k] = v

    if not received_hash:
        return None

    check_string = "\n".join(f"{k}={data_map[k]}" for k in sorted(data_map.keys()))
    secret_key = hmac.new(
        b"WebAppData",
        token.encode("utf-8"),
        hashlib.sha256,
    ).digest()
    expected_hash = hmac.new(
        secret_key,
        check_string.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()

    if not hmac.compare_digest(expected_hash, received_hash):
        return None

    auth_date = 0
    raw_auth_date = data_map.get("auth_date")
    if raw_auth_date is not None:
        try:
            auth_date = int(raw_auth_date)
        except ValueError:
            return None
        current = int(time.time()) if now_ts is None else now_ts
        if max_age_seconds > 0 and (current - auth_date) > max_age_seconds:
            return None

    raw_user = data_map.get("user")
    if not raw_user:
        return None
    try:
        user_obj = json.loads(raw_user)
    except json.JSONDecodeError:
        return None
    if not isinstance(user_obj, dict) or "id" not in user_obj:
        return None

    return VerifiedWebAppUser(
        telegram_user_id=int(user_obj["id"]),
        first_name=user_obj.get("first_name"),
        username=user_obj.get("username"),
        auth_date=auth_date,
    )
