import unittest
from unittest.mock import patch

from flow import (
    binding_label,
    key_binding_pressed,
    key_poll_names,
    normalize_binding,
)


class HotkeyBindingTests(unittest.TestCase):
    def test_normalizes_key_combinations(self):
        self.assertEqual(
            normalize_binding("shift+ctrl+space"),
            "key:ctrl+shift+space",
        )
        self.assertEqual(
            normalize_binding("key:space+alt"),
            "key:alt+space",
        )

    def test_labels_key_combinations(self):
        self.assertEqual(
            binding_label("key:ctrl+shift+space"),
            "Ctrl + Shift + Space",
        )

    def test_poll_names_returns_combo_parts(self):
        self.assertEqual(
            key_poll_names("key:ctrl+shift+space"),
            ["ctrl", "shift", "space"],
        )

    def test_combo_requires_all_keys(self):
        pressed = {"ctrl", "shift"}

        with patch("flow.keyboard.is_pressed", side_effect=lambda key: key in pressed):
            self.assertFalse(key_binding_pressed("key:ctrl+shift+space"))

        pressed.add("space")
        with patch("flow.keyboard.is_pressed", side_effect=lambda key: key in pressed):
            self.assertTrue(key_binding_pressed("key:ctrl+shift+space"))


if __name__ == "__main__":
    unittest.main()
