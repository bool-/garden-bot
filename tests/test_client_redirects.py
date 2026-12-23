"""The login cookie must never be resent to a redirect target."""

import contextlib
import io
import unittest
from unittest import mock

import websockets

from network.client import (
    MagicGardenClient, _NoRedirectConnect, describe_auth_failure, redirect_error,
)


class FakeResponse:
    def __init__(self, status, headers=None, body=""):
        self.status, self.headers, self.body = status, headers or {}, body

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def text(self):
        return self.body

    async def read(self):
        return self.body.encode()


class FakeSession:
    closed = False

    def __init__(self, response):
        self.response, self.calls = response, []

    def get(self, url, **kwargs):
        self.calls.append(kwargs)
        return self.response

    post = get


def make_client(response):
    client = MagicGardenClient(mock.Mock(), mock.Mock(cookies="session=secret", player_id="p"))
    client._http = FakeSession(response)
    return client


class HelperTest(unittest.TestCase):
    def test_redirect_error(self):
        self.assertIsNone(redirect_error(200, None))
        self.assertIsNone(redirect_error(409, None))
        message = redirect_error(302, "https://other.example/path?key=value")
        self.assertIn("other.example", message)
        self.assertNotIn("value", message)

    def test_auth_failure_hides_the_body(self):
        self.assertEqual(describe_auth_failure(200, '{"kind": "guest", "email": "x"}'),
                         "HTTP 200, kind='guest'")
        for body in ("<html>private</html>", "[]", '{"kind": {"private": 1}}'):
            self.assertEqual(describe_auth_failure(500, body), "HTTP 500, no kind")


class HttpRedirectTest(unittest.IsolatedAsyncioTestCase):
    async def test_authenticate_rejects_redirect(self):
        client = make_client(FakeResponse(302, {"Location": "https://other.example/"}))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(await client.authenticate("MG1"), (None, None))
        self.assertIs(client._http.calls[0]["allow_redirects"], False)
        self.assertIn("other.example", out.getvalue())

    async def test_companion_fetch_reports_a_redirect_once(self):
        client = make_client(FakeResponse(307, {"Location": "https://other.example/"}))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            await client._companion_fetches("MG1", ["/me"])
            await client._companion_fetches("MG1", ["/me"])
        self.assertTrue(all(c["allow_redirects"] is False for c in client._http.calls))
        self.assertEqual(out.getvalue().count("not followed"), 1)


class WebSocketRedirectTest(unittest.IsolatedAsyncioTestCase):
    async def test_cookie_is_not_sent_to_the_redirect_target(self):
        seen = []

        def record(connection, request):
            seen.append(request.headers.get("Cookie"))
            return connection.respond(403, "no")

        async def handler(ws):
            pass

        async with websockets.serve(handler, "127.0.0.1", 0, process_request=record) as target:
            port = target.sockets[0].getsockname()[1]

            def redirect(connection, request):
                response = connection.respond(302, "")
                response.headers["Location"] = f"ws://localhost:{port}/"
                return response

            async with websockets.serve(handler, "127.0.0.1", 0, process_request=redirect) as origin:
                url = f"ws://127.0.0.1:{origin.sockets[0].getsockname()[1]}/"
                headers = {"Cookie": "session=secret"}
                with self.assertRaisesRegex(ConnectionError, "not followed"):
                    await _NoRedirectConnect(url, additional_headers=headers)
                self.assertEqual(seen, [])
                # Control: the stock client does leak it, so this test can fail.
                with self.assertRaises(websockets.InvalidStatus):
                    await websockets.connect(url, additional_headers=headers)
                self.assertEqual(seen, ["session=secret"])


if __name__ == "__main__":
    unittest.main()
