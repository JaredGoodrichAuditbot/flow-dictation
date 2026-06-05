import unittest

from cleaner import (
    _cleanup_rejection_reason,
    _word_order_ratio,
    _word_overlap_ratio,
)


class CleanerGuardTests(unittest.TestCase):
    def test_overlap_counts_duplicate_drops(self):
        self.assertLess(
            _word_overlap_ratio(
                "can you edit it that I can set a combination",
                "can you set a combination",
            ),
            0.70,
        )

    def test_rejects_reordered_words(self):
        self.assertLess(
            _word_order_ratio(
                "alpha beta gamma delta epsilon",
                "epsilon delta gamma beta alpha",
            ),
            0.90,
        )
        self.assertIn(
            "word order",
            _cleanup_rejection_reason(
                "alpha beta gamma delta epsilon",
                "epsilon delta gamma beta alpha",
            ),
        )

    def test_allows_small_phonetic_substitution(self):
        self.assertIsNone(
            _cleanup_rejection_reason(
                "open audit bought please",
                "open AuditBot please",
            )
        )

    def test_rejects_added_content(self):
        self.assertIn(
            "word expansion",
            _cleanup_rejection_reason(
                "send the report",
                "send the report and add a detailed summary",
            ),
        )


if __name__ == "__main__":
    unittest.main()
