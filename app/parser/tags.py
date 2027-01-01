from __future__ import annotations

import re

_HASHTAG_RE = re.compile(r"(?<!\w)#([a-zA-Z][a-zA-Z0-9_-]{0,31})")


def extract_tags(text: str) -> tuple[str, list[str]]:
    """Strip #hashtags from a note and return (cleaned_text, sorted_unique_tags)."""
    if not text or "#" not in text:
        return text, []
    found: list[str] = []
    seen: set[str] = set()
    for m in _HASHTAG_RE.finditer(text):
        tag = m.group(1).lower()
        if tag not in seen:
            seen.add(tag)
            found.append(tag)
    cleaned = _HASHTAG_RE.sub("", text)
    cleaned = re.sub(r"\s{2,}", " ", cleaned).strip()
    return cleaned, found
