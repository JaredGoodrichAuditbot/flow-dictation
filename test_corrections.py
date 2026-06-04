import os
import tempfile
import unittest

from corrections import (
    CorrectionStore,
    LearningSession,
    apply_corrections,
    extract_corrections,
)


class CorrectionExtractionTests(unittest.TestCase):
    def test_single_word_spelling_correction(self):
        self.assertEqual(
            extract_corrections("I saw a parakeet ", "I saw a parrakeet "),
            [{"source": "parakeet", "target": "parrakeet"}],
        )

    def test_phrase_correction(self):
        self.assertEqual(
            extract_corrections("open audit bought ", "open AuditBot "),
            [{"source": "audit bought", "target": "AuditBot"}],
        )

    def test_casing_only_correction(self):
        self.assertEqual(
            extract_corrections("hello world ", "Hello world "),
            [{"source": "hello", "target": "Hello"}],
        )

    def test_punctuation_only_correction(self):
        self.assertEqual(
            extract_corrections("hello there ", "hello, there "),
            [{"source": "hello there", "target": "hello, there"}],
        )

    def test_abandoned_edit_due_to_navigation_key(self):
        session = LearningSession("hello world ")
        session.handle_key("left")
        self.assertEqual(session.finish(), [])

    def test_shifted_key_updates_buffer(self):
        session = LearningSession("hello")
        session.handle_key("backspace")
        session.handle_key("h", shifted=True)
        self.assertEqual(session.current_text, "hellH")

    def test_noop_edit_produces_no_correction(self):
        self.assertEqual(extract_corrections("hello world ", "hello world "), [])


class CorrectionApplicationTests(unittest.TestCase):
    def test_exact_word_replacement(self):
        corrections = [{"source": "parakeet", "target": "parrakeet", "count": 2}]
        self.assertEqual(
            apply_corrections("the parakeet flew", corrections),
            "the parrakeet flew",
        )

    def test_phrase_replacement_precedence(self):
        corrections = [
            {"source": "audit", "target": "Audit", "count": 2},
            {"source": "audit bought", "target": "AuditBot", "count": 2},
        ]
        self.assertEqual(
            apply_corrections("open audit bought now", corrections),
            "open AuditBot now",
        )

    def test_no_replacement_inside_partial_words(self):
        corrections = [{"source": "cat", "target": "Kat", "count": 2}]
        self.assertEqual(apply_corrections("concatenate cat", corrections), "concatenate Kat")

    def test_unconfirmed_replacement_is_not_applied(self):
        corrections = [{"source": "parakeet", "target": "parrakeet", "count": 1}]
        self.assertEqual(apply_corrections("parakeet", corrections), "parakeet")

    def test_store_records_counts_without_context(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "corrections.json")
            store = CorrectionStore(path=path)
            store.record_pairs(
                [{"source": "audit bought", "target": "AuditBot"}],
                model="base",
                cleanup=False,
            )
            store.record_pairs(
                [{"source": "audit bought", "target": "AuditBot"}],
                model="base",
                cleanup=True,
            )
            item = store.all()[0]
            self.assertEqual(item["count"], 2)
            self.assertEqual(item["models"], {"base": 2})
            self.assertNotIn("context", item)
            self.assertEqual(store.apply("audit bought"), "AuditBot")


if __name__ == "__main__":
    unittest.main()
