import json
import os
import stat
import tempfile
import unittest
from unittest import mock

import config
from utils.private_file import write_private_json


def mode(path):
    return stat.S_IMODE(os.stat(path).st_mode)


class PrivateFileTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = os.path.join(folder.name, "bot_config.json")

    def test_replaces_content_and_leaves_no_temp_file(self):
        write_private_json(self.path, {"a": 1})
        write_private_json(self.path, {"a": 2})
        with open(self.path, encoding="utf-8") as f:
            self.assertEqual(json.load(f), {"a": 2})
        self.assertEqual(os.listdir(os.path.dirname(self.path)), ["bot_config.json"])

    def test_failed_write_keeps_the_old_file(self):
        write_private_json(self.path, {"a": 1})
        with self.assertRaises(TypeError):
            write_private_json(self.path, {"a": object()})
        with open(self.path, encoding="utf-8") as f:
            self.assertEqual(json.load(f), {"a": 1})
        self.assertFalse(os.path.exists(self.path + ".tmp"))

    def test_temp_file_is_requested_as_0600(self):
        with mock.patch("utils.private_file.os.open", wraps=os.open) as opened:
            write_private_json(self.path, {})
        self.assertEqual(opened.call_args.args[2], 0o600)

    @unittest.skipUnless(os.name == "posix", "POSIX mode bits")
    def test_config_savers_end_up_0600(self):
        old = os.umask(0o022)
        self.addCleanup(os.umask, old)
        savers = {
            "cookies": lambda: config.save_cookies("a=b"),
            "room": lambda: config.save_last_room("MG2"),
            "brain": lambda: config.save_brain_settings({"x": 1}),
        }
        for name, save in savers.items():
            with self.subTest(name), mock.patch("config.CONFIG_FILE", self.path):
                for path in (self.path, self.path + ".tmp"):  # both start world-readable
                    with open(path, "w", encoding="utf-8") as f:
                        f.write("{}")
                    os.chmod(path, 0o644)
                save()
                self.assertEqual(mode(self.path), 0o600)


if __name__ == "__main__":
    unittest.main()
