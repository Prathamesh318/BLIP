from __future__ import annotations

import asyncio
import json
import logging
import urllib.request
from typing import Any

logger = logging.getLogger(__name__)


class TelegramBotClient:
    """Async Telegram Bot API client supporting both webhook delivery and long polling."""

    def __init__(self, token: str, timeout_seconds: float = 30.0) -> None:
        self.token = token.strip()
        self.timeout_seconds = timeout_seconds
        self.base_url = f"https://api.telegram.org/bot{self.token}"

    @property
    def is_configured(self) -> bool:
        return bool(self.token)

    async def _post(self, method: str, payload: dict[str, Any]) -> dict[str, Any]:
        if not self.is_configured:
            raise RuntimeError("TELEGRAM_BOT_TOKEN is not configured")
        url = f"{self.base_url}/{method}"

        try:
            import httpx  # type: ignore

            async with httpx.AsyncClient(timeout=self.timeout_seconds + 5.0) as client:
                resp = await client.post(url, json=payload)
                resp.raise_for_status()
                return resp.json()
        except ImportError:
            pass

        def _blocking() -> dict[str, Any]:
            data = json.dumps(payload).encode("utf-8")
            req = urllib.request.Request(
                url,
                data=data,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=self.timeout_seconds + 5.0) as resp:
                return json.loads(resp.read().decode("utf-8"))

        return await asyncio.to_thread(_blocking)

    async def send_message(self, chat_id: int, text: str) -> None:
        await self._post("sendMessage", {"chat_id": chat_id, "text": text})

    async def get_updates(
        self, offset: int | None = None, timeout: int = 25
    ) -> list[dict[str, Any]]:
        payload: dict[str, Any] = {
            "timeout": timeout,
            "allowed_updates": ["message"],
        }
        if offset is not None:
            payload["offset"] = offset
        data = await self._post("getUpdates", payload)
        if not data.get("ok"):
            return []
        result = data.get("result")
        return result if isinstance(result, list) else []

    async def set_webhook(self, url: str, secret_token: str | None = None) -> dict[str, Any]:
        payload: dict[str, Any] = {"url": url, "allowed_updates": ["message"]}
        if secret_token:
            payload["secret_token"] = secret_token
        return await self._post("setWebhook", payload)

    async def delete_webhook(self, drop_pending_updates: bool = False) -> dict[str, Any]:
        return await self._post(
            "deleteWebhook", {"drop_pending_updates": drop_pending_updates}
        )

    async def get_me(self) -> dict[str, Any]:
        data = await self._post("getMe", {})
        result = data.get("result")
        return result if isinstance(result, dict) else {}
