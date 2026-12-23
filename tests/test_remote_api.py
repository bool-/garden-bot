import contextlib
import io
import unittest
from unittest import mock

from aiohttp.test_utils import TestClient, TestServer
from aiohttp import web

import app
from automation.remote import RemoteServer
from utils.remote_config import bind_warning, classify_bind, resolve_remote_url, token_problem


class BindTest(unittest.TestCase):
    def test_classification(self):
        cases = {
            "127.0.0.1": "loopback", "::1": "loopback", "localhost": "loopback",
            "10.0.0.1": "private", "fd00::1": "private",
            "100.64.0.1": "private",  # RFC 6598 shared range, used by mesh VPNs
            "0.0.0.0": "all", "::": "all", "": "all", None: "all", "::ffff:0.0.0.0": "all",
            "8.8.8.8": "public", "::ffff:8.8.8.8": "public",
            "bot.example": "unknown",
        }
        for bind, expected in cases.items():
            with self.subTest(bind=bind):
                self.assertEqual(classify_bind(bind), expected)
                self.assertEqual(bind_warning(bind) is None, expected in ("loopback", "private"))


class TokenAndUrlTest(unittest.TestCase):
    def test_token_length(self):
        self.assertIsNone(token_problem(None))  # generated on first start
        self.assertIsNone(token_problem("x" * 16))
        self.assertIn("shorter", token_problem("x" * 15))
        self.assertIn("string", token_problem(1234567890123456))

    def test_url_order(self):
        self.assertEqual(resolve_remote_url("http://arg", "http://env", "http://cfg"), "http://arg")
        self.assertEqual(resolve_remote_url("", "http://env", "http://cfg"), "http://env")
        self.assertEqual(resolve_remote_url("", None, "http://cfg"), "http://cfg")
        self.assertEqual(resolve_remote_url("", None, None), "")

    def test_remote_without_url_exits(self):
        with mock.patch("sys.argv", ["app.py", "--remote"]), \
                mock.patch("utils.constants.CONFIG_FILE", "does-not-exist.json"), \
                mock.patch.dict("os.environ"), self.assertRaises(SystemExit) as stop:
            app.os.environ.pop("GARDEN_BOT_REMOTE_URL", None)
            app.main()
        self.assertIn("GARDEN_BOT_REMOTE_URL", str(stop.exception))

    def test_serve_refuses_short_token(self):
        config = mock.Mock(remote={"token": "short"})
        with mock.patch("sys.argv", ["app.py", "--headless", "--serve"]), \
                mock.patch("app.load_config", return_value=config), \
                mock.patch("app.os.umask") as umask, \
                mock.patch("app.run_bot") as run_bot, self.assertRaises(SystemExit) as stop:
            app.main()
        umask.assert_called_once_with(0o077)
        run_bot.assert_not_called()
        self.assertNotIn("short'", str(stop.exception))


class UnauthorizedLogTest(unittest.IsolatedAsyncioTestCase):
    async def test_401_is_logged_without_the_token(self):
        server = RemoteServer(None, None, None, "correct-token-value")
        web_app = web.Application(middlewares=[server._auth])

        async def ok(request):
            return web.Response(text="ok")

        web_app.router.add_get("/api/state", ok)
        out = io.StringIO()
        async with TestClient(TestServer(web_app)) as client:
            with contextlib.redirect_stdout(out):
                for token in ("wrong-secret", "wröng-secret"):
                    r = await client.get("/api/state", headers={"Authorization": f"Bearer {token}"})
                    self.assertEqual(r.status, 401)
            r = await client.get("/api/state", headers={"Authorization": "Bearer correct-token-value"})
            self.assertEqual(r.status, 200)
        self.assertEqual(out.getvalue().count("401"), 1)  # throttled
        self.assertNotIn("secret", out.getvalue())


if __name__ == "__main__":
    unittest.main()
