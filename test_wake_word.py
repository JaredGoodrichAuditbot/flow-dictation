import unittest

from flow import _stop_word_heard, _strip_wake_markers, _wake_word_heard


class WakeWordTests(unittest.TestCase):
    def test_exact_and_common_misheard_wake_words(self):
        self.assertTrue(_wake_word_heard("Jarvis"))
        self.assertTrue(_wake_word_heard("Javis"))
        self.assertTrue(_wake_word_heard("Hi Jovis."))
        self.assertTrue(_wake_word_heard("Jar Vis hello"))

    def test_unrelated_text_does_not_trigger(self):
        self.assertFalse(_wake_word_heard("hello world"))

    def test_strip_wake_and_stop_markers(self):
        self.assertEqual(_strip_wake_markers("Jovis, hello over"), "hello")
        self.assertEqual(_strip_wake_markers("Jar Vis hello ova"), "hello")
        self.assertEqual(
            _strip_wake_markers("I was just testing. Over. Over"),
            "I was just testing",
        )

    def test_stop_word_detection_handles_common_variants(self):
        self.assertTrue(_stop_word_heard("over"))
        self.assertTrue(_stop_word_heard("ova"))
        self.assertTrue(_stop_word_heard("ober"))


if __name__ == "__main__":
    unittest.main()
