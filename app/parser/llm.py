from __future__ import annotations

import asyncio
import json
import logging
import urllib.error
import urllib.request
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any, Callable, Coroutine, Protocol

from app.domain.models import ParsedEntry

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = """You are a strict micro-log parser for a daily expense and habit tracker.
Extract zero or more entries from the user's short text message and return ONLY valid JSON:
{
  "entries": [
    {
      "kind": "expense" | "habit",
      "item": "short lowercase item label (e.g., auto, coffee, gym, walk)",
      "category": "one of: transport, food, groceries, bills, shopping, personal, health, entertainment, fitness, mindfulness, reading, learning, hydration, recovery, nutrition, other",
      "amount": number or null,
      "currency": "3-letter code like INR, USD, EUR or null",
      "value": number or null,
      "unit": "min, steps, km, pages, reps, glasses, hrs, count, or null"
    }
  ]
}
Rules:
- For expenses: set amount (positive number) and category, leave value/unit null.
- For habits: set value (positive number, or 1 for done/binary habits) and unit, leave amount/currency null.
- Convert hours to minutes for workouts/study (e.g. 1.5h -> 90 min), except sleep which stays in hrs.
- If the message is casual chat, greeting, or contains no loggable expense or habit, return {"entries": []}.
"""


class AsyncJsonPostFn(Protocol):
    def __call__(
        self,
        url: str,
        headers: dict[str, str],
        payload: dict[str, Any],
        timeout_seconds: float,
    ) -> Coroutine[Any, Any, dict[str, Any]]: ...


async def default_json_post(
    url: str,
    headers: dict[str, str],
    payload: dict[str, Any],
    timeout_seconds: float,
) -> dict[str, Any]:
    """Post JSON using httpx if available, else stdlib urllib in a worker thread."""
    try:
        import httpx  # type: ignore

        async with httpx.AsyncClient(timeout=timeout_seconds) as client:
            resp = await client.post(url, headers=headers, json=payload)
            if resp.is_error:
                raise RuntimeError(f"HTTP {resp.status_code}: {resp.text[:500]}")
            return resp.json()
    except ImportError:
        pass

    def _blocking_post() -> dict[str, Any]:
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(url, data=data, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=timeout_seconds) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")[:500]
            raise RuntimeError(f"HTTP {exc.code}: {body}") from exc

    return await asyncio.to_thread(_blocking_post)


def _parse_json_content(content: str) -> dict[str, Any]:
    cleaned = content.strip()
    if cleaned.startswith("```"):
        lines = cleaned.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        cleaned = "\n".join(lines).strip()
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start != -1 and end > start:
            return json.loads(cleaned[start : end + 1])
        raise


@dataclass(slots=True)
class LLMParserConfig:
    provider: str = "none"  # "none" | "openai" | "gemini"
    api_key: str = ""
    model: str = ""
    base_url: str = ""
    timeout_seconds: float = 8.0

    @property
    def is_enabled(self) -> bool:
        return self.provider.lower() in {"openai", "gemini"} and bool(self.api_key.strip())


class LLMFallbackParser:
    """Optional structured-output LLM parser for ambiguous or conversational notes."""

    def __init__(
        self,
        config: LLMParserConfig,
        post_fn: AsyncJsonPostFn | None = None,
    ) -> None:
        self.config = config
        self._post_fn = post_fn or default_json_post

    @property
    def is_enabled(self) -> bool:
        return self.config.is_enabled

    async def parse(self, text: str, default_currency: str = "INR") -> list[ParsedEntry]:
        if not self.is_enabled or not text.strip():
            return []

        provider = self.config.provider.lower()
        try:
            if provider == "openai":
                raw_json = await self._call_openai(text, default_currency)
            elif provider == "gemini":
                raw_json = await self._call_gemini(text, default_currency)
            else:
                return []
        except Exception as exc:
            logger.warning("LLM fallback parse failed (%s): %s", provider, exc)
            return []

        return self._validate_entries(raw_json)

    async def _call_openai(self, text: str, default_currency: str) -> dict[str, Any]:
        base = self.config.base_url.rstrip("/") if self.config.base_url else "https://api.openai.com/v1"
        model = self.config.model or "gpt-4o-mini"
        url = f"{base}/chat/completions"
        headers = {
            "Authorization": f"Bearer {self.config.api_key}",
            "Content-Type": "application/json",
        }
        if "openrouter.ai" in base:
            headers["HTTP-Referer"] = "https://localhost"
            headers["X-Title"] = "Micro-Tracker"
        payload: dict[str, Any] = {
            "model": model,
            "temperature": 0,
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {
                    "role": "user",
                    "content": f"Default currency: {default_currency}\nMessage: {text}",
                },
            ],
        }
        # Free router models often reject strict response_format; rely on SYSTEM_PROMPT + JSON extraction.
        if model != "openrouter/free" and not model.endswith(":free"):
            payload["response_format"] = {"type": "json_object"}
        data = await self._post_fn(url, headers, payload, self.config.timeout_seconds)
        content = data["choices"][0]["message"]["content"]
        return _parse_json_content(content)

    async def _call_gemini(self, text: str, default_currency: str) -> dict[str, Any]:
        base = (
            self.config.base_url.rstrip("/")
            if self.config.base_url
            else "https://generativelanguage.googleapis.com/v1beta"
        )
        model = self.config.model or "gemini-2.5-flash"
        url = f"{base}/models/{model}:generateContent?key={self.config.api_key}"
        headers = {"Content-Type": "application/json"}
        payload = {
            "systemInstruction": {"parts": [{"text": SYSTEM_PROMPT}]},
            "contents": [
                {
                    "role": "user",
                    "parts": [
                        {
                            "text": f"Default currency: {default_currency}\nMessage: {text}"
                        }
                    ],
                }
            ],
            "generationConfig": {
                "temperature": 0,
                "responseMimeType": "application/json",
            },
        }
        data = await self._post_fn(url, headers, payload, self.config.timeout_seconds)
        content = data["candidates"][0]["content"]["parts"][0]["text"]
        return _parse_json_content(content)

    def _validate_entries(self, raw_json: dict[str, Any]) -> list[ParsedEntry]:
        entries_raw = raw_json.get("entries")
        if not isinstance(entries_raw, list):
            return []

        results: list[ParsedEntry] = []
        for item_obj in entries_raw:
            if not isinstance(item_obj, dict):
                continue
            kind = str(item_obj.get("kind", "")).lower().strip()
            item = str(item_obj.get("item", "")).lower().strip()
            category = str(item_obj.get("category", "other")).lower().strip() or "other"
            if kind not in {"expense", "habit"} or not item:
                continue

            if kind == "expense":
                raw_amt = item_obj.get("amount")
                try:
                    amount = Decimal(str(raw_amt))
                except (InvalidOperation, TypeError, ValueError):
                    continue
                if amount <= 0:
                    continue
                currency = item_obj.get("currency")
                cur_str = str(currency).upper().strip() if currency else None
                results.append(
                    ParsedEntry(
                        kind="expense",
                        item=item[:64],
                        category=category[:32],
                        amount=amount,
                        currency=cur_str,
                        parser_source="llm",
                        confidence=0.88,
                    )
                )
            else:
                raw_val = item_obj.get("value", 1)
                try:
                    val = float(raw_val) if raw_val is not None else 1.0
                except (TypeError, ValueError):
                    val = 1.0
                if val <= 0:
                    continue
                unit = str(item_obj.get("unit") or "count").strip()
                results.append(
                    ParsedEntry(
                        kind="habit",
                        item=item[:64],
                        category=category[:32],
                        value=val,
                        unit=unit[:16],
                        parser_source="llm",
                        confidence=0.88,
                    )
                )
        return results
