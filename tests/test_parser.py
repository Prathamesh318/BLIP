from __future__ import annotations

import json
import unittest
from decimal import Decimal

from app.parser.hybrid import HybridParser
from app.parser.llm import LLMFallbackParser, LLMParserConfig


class TestHybridParser(unittest.IsolatedAsyncioTestCase):
    async def test_prompt_examples(self) -> None:
        parser = HybridParser()

        r1 = await parser.parse("auto 140")
        self.assertEqual(len(r1.entries), 1)
        self.assertEqual(r1.entries[0].kind, "expense")
        self.assertEqual(r1.entries[0].item, "auto")
        self.assertEqual(r1.entries[0].category, "transport")
        self.assertEqual(r1.entries[0].amount, Decimal("140"))
        self.assertFalse(r1.used_llm)

        r2 = await parser.parse("gym 45m")
        self.assertEqual(len(r2.entries), 1)
        self.assertEqual(r2.entries[0].kind, "habit")
        self.assertEqual(r2.entries[0].item, "gym")
        self.assertEqual(r2.entries[0].category, "fitness")
        self.assertEqual(r2.entries[0].value, 45.0)
        self.assertEqual(r2.entries[0].unit, "min")

        r3 = await parser.parse("walk 5200")
        self.assertEqual(len(r3.entries), 1)
        self.assertEqual(r3.entries[0].kind, "habit")
        self.assertEqual(r3.entries[0].item, "walk")
        self.assertEqual(r3.entries[0].value, 5200.0)
        self.assertEqual(r3.entries[0].unit, "steps")

    async def test_expense_variations_and_currencies(self) -> None:
        parser = HybridParser()

        cases = [
            ("$12.50 coffee", "coffee", "food", Decimal("12.50"), "USD"),
            ("₹250 lunch", "lunch", "food", Decimal("250"), "INR"),
            ("spent 300 on dinner", "dinner", "food", Decimal("300"), None),
            ("paid Rs 1,200 for wifi", "wifi", "bills", Decimal("1200"), "INR"),
            ("140 auto", "auto", "transport", Decimal("140"), None),
            ("groceries 950", "groceries", "groceries", Decimal("950"), None),
        ]
        for text, exp_item, exp_cat, exp_amt, exp_cur in cases:
            res = await parser.parse(text)
            self.assertEqual(len(res.entries), 1, f"Failed for {text}")
            entry = res.entries[0]
            self.assertEqual(entry.kind, "expense")
            self.assertEqual(entry.item, exp_item)
            self.assertEqual(entry.category, exp_cat)
            self.assertEqual(entry.amount, exp_amt)
            self.assertEqual(entry.currency, exp_cur)

    async def test_habit_variations_and_unit_normalization(self) -> None:
        parser = HybridParser()

        r_study = await parser.parse("study 1.5h")
        self.assertEqual(r_study.entries[0].kind, "habit")
        self.assertEqual(r_study.entries[0].value, 90.0)
        self.assertEqual(r_study.entries[0].unit, "min")

        r_sleep = await parser.parse("sleep 7.5h")
        self.assertEqual(r_sleep.entries[0].kind, "habit")
        self.assertEqual(r_sleep.entries[0].value, 7.5)
        self.assertEqual(r_sleep.entries[0].unit, "hrs")

        r_read = await parser.parse("read 25 pages")
        self.assertEqual(r_read.entries[0].kind, "habit")
        self.assertEqual(r_read.entries[0].value, 25.0)
        self.assertEqual(r_read.entries[0].unit, "pages")

        r_binary = await parser.parse("meditated")
        self.assertEqual(r_binary.entries[0].kind, "habit")
        self.assertEqual(r_binary.entries[0].item, "meditate")
        self.assertEqual(r_binary.entries[0].value, 1.0)
        self.assertEqual(r_binary.entries[0].unit, "count")

    async def test_multi_entry_message(self) -> None:
        parser = HybridParser()
        res = await parser.parse("auto 140\ngym 45m, coffee 120; walk 5,200")
        self.assertEqual(len(res.entries), 4)
        self.assertEqual([e.item for e in res.entries], ["auto", "gym", "coffee", "walk"])

    async def test_unparseable_casual_chat_without_llm(self) -> None:
        parser = HybridParser()
        res = await parser.parse("hey good morning how are you doing today?")
        self.assertEqual(len(res.entries), 0)
        self.assertEqual(len(res.unparsed_segments), 1)

    async def test_llm_fallback_openai_and_gemini(self) -> None:
        async def fake_openai_post(url, headers, payload, timeout):
            return {
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "entries": [
                                        {
                                            "kind": "expense",
                                            "item": "biryani",
                                            "category": "food",
                                            "amount": 280,
                                            "currency": "INR",
                                            "value": None,
                                            "unit": None,
                                        }
                                    ]
                                }
                            )
                        }
                    }
                ]
            }

        openai_llm = LLMFallbackParser(
            LLMParserConfig(provider="openai", api_key="test-key"),
            post_fn=fake_openai_post,
        )
        parser = HybridParser(llm_parser=openai_llm)
        res = await parser.parse("grabbed biryani with friends for two eighty")
        self.assertTrue(res.used_llm)
        self.assertEqual(len(res.entries), 1)
        self.assertEqual(res.entries[0].item, "biryani")
        self.assertEqual(res.entries[0].amount, Decimal("280"))
        self.assertEqual(res.entries[0].parser_source, "llm")

        async def fake_gemini_post(url, headers, payload, timeout):
            return {
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {
                                    "text": json.dumps(
                                        {
                                            "entries": [
                                                {
                                                    "kind": "habit",
                                                    "item": "yoga",
                                                    "category": "fitness",
                                                    "amount": None,
                                                    "currency": None,
                                                    "value": 30,
                                                    "unit": "min",
                                                }
                                            ]
                                        }
                                    )
                                }
                            ]
                        }
                    }
                ]
            }

        gemini_llm = LLMFallbackParser(
            LLMParserConfig(provider="gemini", api_key="test-key"),
            post_fn=fake_gemini_post,
        )
        parser_g = HybridParser(llm_parser=gemini_llm)
        res_g = await parser_g.parse("did a morning yoga flow for half an hour")
        self.assertTrue(res_g.used_llm)
        self.assertEqual(res_g.entries[0].item, "yoga")
        self.assertEqual(res_g.entries[0].value, 30.0)
        self.assertEqual(res_g.entries[0].unit, "min")

    async def test_openrouter_free_omits_response_format_and_parses_fenced_json(self) -> None:
        captured_payload = {}

        async def fake_openrouter_post(url, headers, payload, timeout):
            captured_payload.update(payload)
            return {
                "choices": [
                    {
                        "message": {
                            "content": 'Here is the JSON:\n```json\n{"entries":[{"kind":"expense","item":"snacks","category":"food","amount":90,"currency":"INR","value":null,"unit":null}]}\n```'
                        }
                    }
                ]
            }

        or_llm = LLMFallbackParser(
            LLMParserConfig(
                provider="openai",
                api_key="test-key",
                model="openrouter/free",
                base_url="https://openrouter.ai/api/v1",
            ),
            post_fn=fake_openrouter_post,
        )
        parser = HybridParser(llm_parser=or_llm)
        res = await parser.parse("bought some snacks near metro for ninety")
        self.assertNotIn("response_format", captured_payload)
        self.assertTrue(res.used_llm)
        self.assertEqual(res.entries[0].item, "snacks")
        self.assertEqual(res.entries[0].amount, Decimal("90"))


if __name__ == "__main__":
    unittest.main()
