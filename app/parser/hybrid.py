from __future__ import annotations

from dataclasses import dataclass, field

from app.domain.models import ParsedEntry
from app.parser.llm import LLMFallbackParser
from app.parser.rules import parse_segment_deterministic, split_candidate_segments


@dataclass(slots=True)
class ParseResult:
    entries: list[ParsedEntry] = field(default_factory=list)
    unparsed_segments: list[str] = field(default_factory=list)
    used_llm: bool = False


class HybridParser:
    """Fast deterministic parser with optional LLM fallback for ambiguous notes."""

    def __init__(
        self,
        llm_parser: LLMFallbackParser | None = None,
        llm_confidence_threshold: float = 0.85,
    ) -> None:
        self.llm_parser = llm_parser
        self.llm_confidence_threshold = llm_confidence_threshold

    async def parse(self, text: str, default_currency: str = "INR") -> ParseResult:
        segments = split_candidate_segments(text)
        if not segments:
            return ParseResult()

        deterministic_entries: list[ParsedEntry] = []
        fallback_segments: list[str] = []
        low_conf_fallbacks: dict[str, ParsedEntry] = {}

        for seg in segments:
            parsed = parse_segment_deterministic(seg)
            if parsed is None:
                fallback_segments.append(seg)
            elif parsed.confidence < self.llm_confidence_threshold and (
                self.llm_parser and self.llm_parser.is_enabled
            ):
                fallback_segments.append(seg)
                low_conf_fallbacks[seg] = parsed
            else:
                deterministic_entries.append(parsed)

        if not fallback_segments:
            return ParseResult(entries=deterministic_entries, unparsed_segments=[], used_llm=False)

        if self.llm_parser and self.llm_parser.is_enabled:
            llm_input = "\n".join(fallback_segments)
            llm_entries = await self.llm_parser.parse(llm_input, default_currency=default_currency)
            if llm_entries:
                return ParseResult(
                    entries=deterministic_entries + llm_entries,
                    unparsed_segments=[],
                    used_llm=True,
                )

        # If LLM is unavailable or returned nothing, keep any low-confidence rule matches
        # and report truly unparseable segments.
        kept_entries = list(deterministic_entries)
        unparsed: list[str] = []
        for seg in fallback_segments:
            if seg in low_conf_fallbacks:
                kept_entries.append(low_conf_fallbacks[seg])
            else:
                unparsed.append(seg)

        return ParseResult(
            entries=kept_entries,
            unparsed_segments=unparsed,
            used_llm=False,
        )
