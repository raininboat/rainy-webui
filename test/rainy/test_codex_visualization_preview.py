"""Exercise the HTTP boundary of the dedicated Codex visualization service."""

import base64
from contextlib import ExitStack
import http.client
import importlib.util
import json
from pathlib import Path
import re
import socket
import tempfile
import threading
import unittest
from unittest.mock import patch


SOURCE = Path(__file__).resolve().parents[2] / 'deploy/rainy-sso/codex-visualization-preview.py'
SPEC = importlib.util.spec_from_file_location('codex_visualization_preview', SOURCE)
preview = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(preview)


class UnixHTTPConnection(http.client.HTTPConnection):
    def __init__(self, path):
        super().__init__('localhost', timeout=3)
        self.path = path

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(str(self.path))


def request(connection, method, path, **kwargs):
    try:
        connection.request(method, path, **kwargs)
        response = connection.getresponse()
        return response.status, response.headers, response.read()
    finally:
        connection.close()


class PreviewTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.socket_path = Path(stack.enter_context(tempfile.TemporaryDirectory())) / 'preview.sock'
        grants = preview.Grants()
        self.private = stack.enter_context(preview.grant_listener(self.socket_path, grants))
        self.public = stack.enter_context(preview.PreviewServer(
            ('127.0.0.1', 0), grants, 'https://preview.example.test', 'https://chat.example.test'
        ))
        for server in (self.private, self.public):
            thread = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': 0.01}, daemon=True)
            thread.start()
            stack.callback(thread.join)
            stack.callback(server.shutdown)

    def private_request(self, method, path, **kwargs):
        return request(UnixHTTPConnection(self.socket_path), method, path, **kwargs)

    def public_request(self, method, path, *, host='preview.example.test', **kwargs):
        connection = http.client.HTTPConnection('127.0.0.1', self.public.server_port, timeout=3)
        return request(connection, method, path, headers={'Host': host}, **kwargs)

    def test_only_private_listener_can_register_html(self):
        self.assertEqual(self.public_request('POST', '/grants', body=b'<p>test</p>')[0], 404)
        self.assertEqual(self.public_request('GET', '/health', host='chat.example.test')[0], 404)
        self.assertEqual(json.loads(self.public_request('GET', '/health')[2]), {'status': True})
        self.assertEqual(json.loads(self.private_request('GET', '/health')[2]), {'status': True})
        self.assertEqual(self.socket_path.stat().st_mode & 0o777, 0o660)

    def test_registered_html_is_emitted_only_inside_the_sandbox(self):
        artifact = b'<script>console.log("chart")</script><input type="range">'
        status, _, body = self.private_request('POST', '/grants', body=artifact, headers={'Content-Type': 'text/html'})
        self.assertEqual(status, 201)
        grant = json.loads(body)
        self.assertIsInstance(grant['expires_at'], int)
        status, headers, document = self.public_request('GET', f"/v/{grant['token']}")
        self.assertEqual(status, 200)
        self.assertEqual(headers['Cache-Control'], 'no-store')
        self.assertIsNone(headers['Access-Control-Allow-Origin'])
        self.assertIsNone(headers['Set-Cookie'])
        self.assertIn('frame-ancestors https://chat.example.test', headers['Content-Security-Policy'])
        self.assertIn(b'sandbox="allow-scripts"', document)
        self.assertIn(b"'codex-visualization-status'", document)
        self.assertNotIn(artifact, document)
        inner = base64.b64decode(re.search(rb'data:text/html;base64,([A-Za-z0-9+/=]+)', document)[1])
        self.assertIn(artifact, inner)
        self.assertIn(preview.CHART_MODULES.encode(), inner)
        self.assertIn(b"connect-src 'none'", inner)
        self.assertIn(b"frame-src 'none'", inner)

    def test_rejects_invalid_registration_and_displays_expiry(self):
        content_type = {'Content-Type': 'text/html'}
        self.assertEqual(self.private_request('POST', '/grants', body=b'\xff', headers=content_type)[0], 400)
        self.assertEqual(self.private_request('POST', '/grants', body=b'')[0], 415)
        self.assertEqual(self.private_request('POST', '/grants', headers={
            **content_type, 'Content-Length': str(preview.MAX_HTML_BYTES + 1)
        })[0], 413)
        with patch.object(preview, 'GRANT_LIFETIME', 0):
            _, _, body = self.private_request('POST', '/grants', body=b'<p>test</p>', headers=content_type)
        status, _, document = self.public_request('GET', f"/v/{json.loads(body)['token']}")
        self.assertEqual(status, 404)
        self.assertIn(b'This preview has expired or is unavailable.', document)
        self.assertNotIn(b'<iframe', document)
