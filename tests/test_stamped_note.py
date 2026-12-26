"""The window says what ripe Gold/Rainbow crops are really doing."""

import unittest

try:
    from ui.qt_components.model import stamped_note
except ImportError:  # the headless bot has no PyQt6
    stamped_note = None


@unittest.skipIf(stamped_note is None, "PyQt6 is not installed")
class StampedNoteTest(unittest.TestCase):
    def test_held_crops_are_not_called_queued(self):
        text, tag = stamped_note({"held_for_weather": 20, "ready_to_harvest": 3}, 5_142_000_000)
        self.assertIn("waiting for weather", text)
        self.assertIn("5.1", text)
        self.assertEqual(tag, "waiting")

    def test_a_real_harvest_is_next(self):
        text, tag = stamped_note({"held_for_weather": 0, "ready_to_harvest": 2}, 1_000_000)
        self.assertNotIn("waiting", text)
        self.assertEqual(tag, "next")

    def test_nothing_held_or_ready_promises_nothing(self):
        self.assertEqual(stamped_note({}, 0)[1], "")


if __name__ == "__main__":
    unittest.main()
