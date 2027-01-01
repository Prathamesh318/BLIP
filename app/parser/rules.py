from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

from app.domain.models import ParsedEntry
from app.parser.categories import (
    HABIT_SPECS,
    infer_expense_category,
    lookup_habit_spec,
)

CURRENCY_SYMBOLS: dict[str, str] = {
    "₹": "INR",
    "$": "USD",
    "€": "EUR",
    "£": "GBP",
}

CURRENCY_CODES: dict[str, str] = {
    "rs": "INR",
    "rs.": "INR",
    "inr": "INR",
    "rupee": "INR",
    "rupees": "INR",
    "usd": "USD",
    "dollar": "USD",
    "dollars": "USD",
    "eur": "EUR",
    "euro": "EUR",
    "euros": "EUR",
    "gbp": "GBP",
    "pound": "GBP",
    "pounds": "GBP",
}

DURATION_MIN_UNITS = {"m", "min", "mins", "minute", "minutes"}
DURATION_HR_UNITS = {"h", "hr", "hrs", "hour", "hours"}
DURATION_SEC_UNITS = {"s", "sec", "secs", "second", "seconds"}

HABIT_UNIT_ALIASES: dict[str, str] = {
    "m": "min",
    "min": "min",
    "mins": "min",
    "minute": "min",
    "minutes": "min",
    "h": "hrs",
    "hr": "hrs",
    "hrs": "hrs",
    "hour": "hrs",
    "hours": "hrs",
    "s": "sec",
    "sec": "sec",
    "secs": "sec",
    "second": "sec",
    "seconds": "sec",
    "km": "km",
    "kms": "km",
    "mi": "miles",
    "mile": "miles",
    "miles": "miles",
    "step": "steps",
    "steps": "steps",
    "p": "pages",
    "pg": "pages",
    "pgs": "pages",
    "page": "pages",
    "pages": "pages",
    "ch": "chapters",
    "chapter": "chapters",
    "chapters": "chapters",
    "l": "L",
    "lt": "L",
    "ltr": "L",
    "liter": "L",
    "liters": "L",
    "litre": "L",
    "litres": "L",
    "ml": "ml",
    "glass": "glasses",
    "glasses": "glasses",
    "cup": "cups",
    "cups": "cups",
    "bottle": "bottles",
    "bottles": "bottles",
    "rep": "reps",
    "reps": "reps",
    "set": "sets",
    "sets": "sets",
}

UNIT_FIRST_DEFAULT_ITEM: dict[str, str] = {
    "steps": "walk",
    "pages": "read",
    "chapters": "read",
    "glasses": "water",
    "L": "water",
    "ml": "water",
}

INCOME_KEYWORDS = {
    "salary", "freelance", "bonus", "refund", "cashback",
    "stipend", "dividend", "income", "payout", "reimbursement",
    "interest", "received", "earned",
}

INCOME_PATTERN = re.compile(
    r"^(?:earned|received|credited|income)\s+"
    r"(?P<cur_pre>[₹$€£]|rs\.?|inr|usd|eur|gbp)?\s*"
    r"(?P<num>\d[\d,]*(?:\.\d+)?)\s*"
    r"(?P<cur_post>[₹$€£]|rs\.?|inr|usd|eur|gbp)?\s*"
    r"(?:from|for|via|as)?\s*"
    r"(?P<item>.*?)\s*$",
    re.IGNORECASE,
)

SPENT_PATTERN = re.compile(
    r"^(?:spent|paid|bought|cost)\s+"
    r"(?P<cur_pre>[₹$€£]|rs\.?|inr|usd|eur|gbp)?\s*"
    r"(?P<num>\d[\d,]*(?:\.\d+)?)\s*"
    r"(?P<cur_post>[₹$€£]|rs\.?|inr|usd|eur|gbp)?\s*"
    r"(?:on|for|at)?\s*"
    r"(?P<item>.+?)\s*$",
    re.IGNORECASE,
)

# Token pattern with optional currency prefix/suffix or habit unit suffix
ITEM_THEN_NUM_RE = re.compile(
    r"^(?P<item>[a-zA-Z][a-zA-Z0-9\s&/+'-]{0,40}?)\s+"
    r"(?P<cur_pre>[₹$€£]|rs\.?|inr|usd|eur|gbp)?\s*"
    r"(?P<num>\d[\d,]*(?:\.\d+)?)\s*"
    r"(?P<unit>[a-zA-Z₹$€£\.]{1,12})?\s*$",
    re.IGNORECASE,
)

NUM_THEN_ITEM_RE = re.compile(
    r"^(?P<cur_pre>[₹$€£]|rs\.?|inr|usd|eur|gbp)?\s*"
    r"(?P<num>\d[\d,]*(?:\.\d+)?)\s*"
    r"(?P<unit>[a-zA-Z₹$€£\.]{1,12})?\s+"
    r"(?P<item>[a-zA-Z][a-zA-Z0-9\s&/+'-]{0,40}?)\s*$",
    re.IGNORECASE,
)

NUM_UNIT_ONLY_RE = re.compile(
    r"^(?P<num>\d[\d,]*(?:\.\d+)?)\s*(?P<unit>steps?|pages?|pgs|glasses|l|ml|km|kms)\s*$",
    re.IGNORECASE,
)


def split_candidate_segments(text: str) -> list[str]:
    """Split a chat message into candidate micro-note lines/segments."""
    cleaned = text.strip()
    if not cleaned:
        return []

    segments: list[str] = []
    for raw_line in cleaned.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        # Split on semicolons or commas followed by a new phrase (preserving 5,200).
        parts = re.split(r"\s*;\s*|,\s+(?=[a-zA-Z₹$€£])", line)
        for part in parts:
            p = part.strip(" -•*")
            if p:
                segments.append(p)
    return segments


def _parse_number(raw_num: str) -> float | None:
    try:
        return float(raw_num.replace(",", ""))
    except ValueError:
        return None


def _parse_decimal(raw_num: str) -> Decimal | None:
    try:
        return Decimal(raw_num.replace(",", ""))
    except InvalidOperation:
        return None


def _detect_currency(token: str | None) -> str | None:
    if not token:
        return None
    stripped = token.strip()
    if stripped in CURRENCY_SYMBOLS:
        return CURRENCY_SYMBOLS[stripped]
    return CURRENCY_CODES.get(stripped.lower())


def _normalize_habit_value_and_unit(
    item: str,
    raw_unit: str | None,
    value: float,
) -> tuple[float, str]:
    spec = lookup_habit_spec(item)
    canonical_item = spec.canonical_item if spec else item.lower().strip()

    if raw_unit:
        u_lower = raw_unit.lower().rstrip(".")
        if u_lower == "m" and canonical_item in {"swim", "pool"} and value >= 200:
            return value, "meters"
        if u_lower in DURATION_HR_UNITS:
            if canonical_item == "sleep":
                return value, "hrs"
            return round(value * 60, 2), "min"
        if u_lower in DURATION_MIN_UNITS:
            return value, "min"
        if u_lower in DURATION_SEC_UNITS:
            return value, "sec"
        mapped = HABIT_UNIT_ALIASES.get(u_lower)
        if mapped:
            return value, mapped
        return value, u_lower

    if spec:
        return value, spec.default_unit
    return value, "count"


def _build_habit_entry(
    raw_item: str,
    value: float,
    raw_unit: str | None,
    confidence: float = 0.95,
) -> ParsedEntry:
    clean_item = re.sub(r"\s+", " ", raw_item.strip().lower())
    # Strip trailing "done" or checkmark from habit phrases like "gym done"
    clean_item = re.sub(r"\s+(?:done|completed|check|✓|✔)$", "", clean_item).strip()
    spec = lookup_habit_spec(clean_item)
    canonical_item = spec.canonical_item if spec else clean_item
    category = spec.category if spec else "habits"
    norm_val, norm_unit = _normalize_habit_value_and_unit(canonical_item, raw_unit, value)
    return ParsedEntry(
        kind="habit",
        item=canonical_item,
        category=category,
        value=norm_val,
        unit=norm_unit,
        parser_source="rule",
        confidence=confidence,
    )


def _build_income_entry(
    raw_item: str,
    raw_num: str,
    currency: str | None,
    confidence: float = 0.94,
) -> ParsedEntry | None:
    amount = _parse_decimal(raw_num)
    if amount is None or amount <= 0:
        return None
    clean_item = re.sub(r"\s+", " ", (raw_item or "income").strip().lower())
    clean_item = re.sub(r"^(?:from|for|via|as)\s+", "", clean_item).strip() or "income"
    return ParsedEntry(
        kind="income",
        item=clean_item[:64],
        category="income",
        amount=amount,
        currency=currency,
        parser_source="rule",
        confidence=confidence,
    )


def _build_expense_entry(
    raw_item: str,
    raw_num: str,
    currency: str | None,
    confidence: float | None = None,
) -> ParsedEntry | None:
    amount = _parse_decimal(raw_num)
    if amount is None or amount <= 0:
        return None
    clean_item = re.sub(r"\s+", " ", raw_item.strip().lower())
    clean_item = re.sub(r"^(?:on|for|at)\s+", "", clean_item).strip()
    if not clean_item:
        return None
    # Detect natural income nouns like "salary 60000" or "refund 450"
    tokens = set(clean_item.split())
    if tokens & INCOME_KEYWORDS:
        return _build_income_entry(clean_item, raw_num, currency, confidence=0.93)
    category, is_known = infer_expense_category(clean_item)
    conf = confidence if confidence is not None else (0.95 if is_known else 0.78)
    return ParsedEntry(
        kind="expense",
        item=clean_item,
        category=category,
        amount=amount,
        currency=currency,
        parser_source="rule",
        confidence=conf,
    )


def parse_segment_deterministic(segment: str) -> ParsedEntry | None:
    """Attempt to parse a single micro-note line deterministically."""
    text = segment.strip()
    if not text:
        return None

    # 0. Explicit income phrase ("received 2000 from rohan", "earned 5000 freelance")
    inc_match = INCOME_PATTERN.match(text)
    if inc_match:
        cur = _detect_currency(inc_match.group("cur_pre")) or _detect_currency(
            inc_match.group("cur_post")
        )
        return _build_income_entry(
            inc_match.group("item") or "income",
            inc_match.group("num"),
            cur,
            confidence=0.95,
        )

    # 1. Explicit "spent/paid/bought <amount> on/for <item>"
    spent_match = SPENT_PATTERN.match(text)
    if spent_match:
        cur = _detect_currency(spent_match.group("cur_pre")) or _detect_currency(
            spent_match.group("cur_post")
        )
        return _build_expense_entry(
            spent_match.group("item"),
            spent_match.group("num"),
            cur,
            confidence=0.95,
        )

    # 2. "<num> <habit_unit>" without item, e.g. "5200 steps", "8 glasses"
    num_unit_only = NUM_UNIT_ONLY_RE.match(text)
    if num_unit_only:
        val = _parse_number(num_unit_only.group("num"))
        raw_unit = num_unit_only.group("unit")
        norm_unit = HABIT_UNIT_ALIASES.get(raw_unit.lower(), raw_unit.lower())
        item = UNIT_FIRST_DEFAULT_ITEM.get(norm_unit)
        if val is not None and val > 0 and item:
            return _build_habit_entry(item, val, raw_unit, confidence=0.92)

    # 3. "<item> <number>[unit/currency]" (most common: "auto 140", "gym 45m", "walk 5200")
    m = ITEM_THEN_NUM_RE.match(text)
    if m:
        item = m.group("item").strip()
        cur_pre = _detect_currency(m.group("cur_pre"))
        raw_num = m.group("num")
        tail = m.group("unit")
        cur_tail = _detect_currency(tail)
        currency = cur_pre or cur_tail

        val = _parse_number(raw_num)
        if val is None or val <= 0:
            return None

        # Explicit currency -> always expense
        if currency is not None:
            return _build_expense_entry(item, raw_num, currency, confidence=0.96)

        # Explicit habit unit -> always habit
        if tail and tail.lower().rstrip(".") in HABIT_UNIT_ALIASES:
            return _build_habit_entry(item, val, tail, confidence=0.97)

        # Unknown trailing token (neither currency nor unit) -> avoid false positives
        if tail:
            return None

        # Bare "<item> <number>" without unit or currency
        habit_spec = lookup_habit_spec(item)
        if habit_spec is not None:
            return _build_habit_entry(item, val, None, confidence=0.94)

        # Reject long prose sentences that happen to end with a number
        if len(item.split()) > 3:
            return None

        return _build_expense_entry(item, raw_num, None)

    # 4. "<currency/number>[unit] <item>" (e.g. "$12 coffee", "140 auto", "45m gym")
    m2 = NUM_THEN_ITEM_RE.match(text)
    if m2:
        cur_pre = _detect_currency(m2.group("cur_pre"))
        raw_num = m2.group("num")
        tail = m2.group("unit")
        cur_tail = _detect_currency(tail)
        currency = cur_pre or cur_tail
        item = m2.group("item").strip()

        val = _parse_number(raw_num)
        if val is None or val <= 0:
            return None

        if currency is not None:
            return _build_expense_entry(item, raw_num, currency, confidence=0.96)

        if tail and tail.lower().rstrip(".") in HABIT_UNIT_ALIASES:
            return _build_habit_entry(item, val, tail, confidence=0.96)

        if tail:
            return None

        habit_spec = lookup_habit_spec(item)
        if habit_spec is not None:
            return _build_habit_entry(item, val, None, confidence=0.93)

        if len(item.split()) > 3:
            return None

        return _build_expense_entry(item, raw_num, None)

    # 5. Binary habit phrases without numbers ("gym done", "meditated", "no sugar")
    normalized = re.sub(r"\s+", " ", text.lower()).strip()
    stripped_done = re.sub(r"\s+(?:done|completed|✓|✔)$", "", normalized).strip()
    has_done_marker = stripped_done != normalized

    if stripped_done in HABIT_SPECS:
        spec = HABIT_SPECS[stripped_done]
        # Avoid interpreting single bare noun like "water" as a log unless "done" or past-tense/binary
        if has_done_marker or spec.default_unit == "count" or stripped_done in {
            "meditated",
            "journaled",
            "flossed",
            "ran",
            "walked",
            "studied",
            "gym",
            "workout",
            "yoga",
        }:
            return ParsedEntry(
                kind="habit",
                item=spec.canonical_item,
                category=spec.category,
                value=1.0,
                unit="count",
                parser_source="rule",
                confidence=0.9,
            )

    return None
