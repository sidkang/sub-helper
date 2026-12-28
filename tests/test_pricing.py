from __future__ import annotations

import unittest

from sub_helper.pricing import (
    PRICING_CUTOVER_AT,
    api_usd_for_row,
    credits_for_row,
    normalize_model,
)


class PricingTests(unittest.TestCase):
    def test_fast_tier_multipliers(self) -> None:
        self.assertEqual(normalize_model("gpt-6-sol", {"service_tier": "priority"}), "gpt-6-sol:fast")
        self.assertEqual(normalize_model("gpt-6-sol", {"service_tier": "default"}), "gpt-6-sol")
        self.assertEqual(normalize_model("gpt-6.3-astra", {"service_tier": "fast"}), "gpt-6.3-astra:fast")

        std_61 = credits_for_row(
            {
                "pricing_key": "gpt-6.1-sol",
                "created_at": PRICING_CUTOVER_AT + 10,
                "uncached_input_tokens": 1_000_000,
                "cached_input_tokens": 0,
                "output_tokens": 0,
            }
        )
        fast_61 = credits_for_row(
            {
                "pricing_key": "gpt-6.1-sol:fast",
                "created_at": PRICING_CUTOVER_AT + 10,
                "uncached_input_tokens": 1_000_000,
                "cached_input_tokens": 0,
                "output_tokens": 0,
            }
        )
        self.assertAlmostEqual(fast_61 / std_61, 2.5)

        std_63 = credits_for_row(
            {
                "pricing_key": "gpt-6.3-astra",
                "created_at": PRICING_CUTOVER_AT + 10,
                "uncached_input_tokens": 1_000_000,
                "cached_input_tokens": 0,
                "output_tokens": 0,
            }
        )
        fast_63 = credits_for_row(
            {
                "pricing_key": "gpt-6.3-astra:fast",
                "created_at": PRICING_CUTOVER_AT + 10,
                "uncached_input_tokens": 1_000_000,
                "cached_input_tokens": 0,
                "output_tokens": 0,
            }
        )
        self.assertAlmostEqual(fast_63 / std_63, 2.0)

    def test_long_context_scales_api_usd_only(self) -> None:
        row = {
            "pricing_key": "gpt-6.2-sol",
            "created_at": PRICING_CUTOVER_AT + 100,
            "uncached_input_tokens": 300_000,
            "cached_input_tokens": 0,
            "output_tokens": 100_000,
        }
        # API USD: 0.3M * (2 * 2) + 0.1M * (10 * 1.5) = 1.2 + 1.5 = 2.7
        self.assertAlmostEqual(api_usd_for_row(row), 2.7)
        # Credits do not scale: 0.3M * 50 + 0.1M * 250 = 15 + 25 = 40
        self.assertAlmostEqual(credits_for_row(row), 40.0)

    def test_image_path_split(self) -> None:
        self.assertEqual(
            normalize_model("gpt-image-2.5", {"request_path": "/v1/images/generations"}),
            "gpt-image-2.5:image",
        )
        self.assertEqual(
            normalize_model("gpt-image-2.5", {"request_path": "/v1/responses"}),
            "gpt-image-2.5:text",
        )


if __name__ == "__main__":
    unittest.main()
