#!/usr/bin/env python3
"""Serve short-lived Codex Visualize grants on a dedicated browser origin."""

import argparse
import base64
from collections import OrderedDict
from contextlib import contextmanager
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, HTTPServer
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import signal
import socketserver
import threading
import time
from urllib.parse import urlsplit


MAX_HTML_BYTES = 1024 * 1024
MAX_GRANT_BYTES = 16 * MAX_HTML_BYTES
MAX_GRANTS = 128
GRANT_LIFETIME = 120
GRANT_PATH = re.compile(r'/v/([A-Za-z0-9_-]{43})')
CHART_MODULES = (
    'https://persistent.oaistatic.com/plugins/visualize/charts/1.2.3/ '
    'https://persistent.oaistatic.com/plugins/visualize/charts/'
    '25aa921f5d1e54ba5fc4676955a4965df60711e0baa6789a68fe70f3eeca2fae/'
)

DOCUMENT_POLICY = (
    f"default-src 'none'; script-src 'unsafe-inline' {CHART_MODULES}; style-src 'unsafe-inline'; "
    "img-src data: blob:; font-src data:; frame-src 'none'; connect-src 'none'; "
    "worker-src 'none'; form-action 'none'; base-uri 'none'"
)
WRAPPER_POLICY = DOCUMENT_POLICY.replace("frame-src 'none'", 'frame-src data:')

DOCUMENT_START = f'''<!doctype html>
<html><head><meta charset="utf-8"><meta name="referrer" content="no-referrer">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="{DOCUMENT_POLICY}">
<style>html {{ color-scheme: light dark }} body {{ margin: 12px }}</style>
<script>
(() => {{
    const openai = {{
        widgetState: null,
        async setWidgetState(state) {{ openai.widgetState = state; }}
    }};
    window.openai = openai;
    let failed = false;
    function report(status) {{
        parent.postMessage({{type: 'codex-visualization-document', status}}, '*');
    }}
    function fail() {{ failed = true; report('error'); }}
    addEventListener('error', (event) => {{
        if (event instanceof ErrorEvent || event.target?.tagName === 'SCRIPT') fail();
    }}, true);
    addEventListener('unhandledrejection', fail);
    addEventListener('DOMContentLoaded', () => {{
        if (!failed) report('ready');
    }}, {{once: true}});
}})();
</script></head><body>'''

WRAPPER_SCRIPT = '''
(() => {
    const chatOrigin = CHAT_ORIGIN;
    const frame = document.getElementById('visualization');
    const text = document.getElementById('status');
    function report(status) {
        if (parent !== window) {
            parent.postMessage({type: 'codex-visualization-status', status}, chatOrigin);
        }
    }
    if (!frame) {
        report('error');
        return;
    }
    function showFailure() {
        clearTimeout(timeout);
        frame.hidden = true;
        text.textContent = 'The visualization could not run.';
        report('error');
    }
    const timeout = setTimeout(showFailure, 6500);
    addEventListener('message', (event) => {
        if (event.source !== frame.contentWindow || event.origin !== 'null' ||
                event.data?.type !== 'codex-visualization-document') return;
        if (event.data.status === 'error') showFailure();
        if (event.data.status === 'ready' && !frame.hidden) {
            clearTimeout(timeout);
            text.textContent = '';
            frame.style.visibility = 'visible';
            report('ready');
        }
    });
    frame.src = frame.dataset.src;
    delete frame.dataset.src;
})();
'''


class Grants:
    def __init__(self):
        self._entries = OrderedDict()
        self._size = 0
        self._lock = threading.Lock()

    def _expire(self, now):
        while self._entries:
            expires, _ = next(iter(self._entries.values()))
            if expires > now:
                break
            _, (_, html) = self._entries.popitem(last=False)
            self._size -= len(html)

    def add(self, html):
        with self._lock:
            now = time.monotonic()
            self._expire(now)
            if len(self._entries) >= MAX_GRANTS or self._size + len(html) > MAX_GRANT_BYTES:
                return None
            token = secrets.token_urlsafe(32)
            self._entries[token] = (now + GRANT_LIFETIME, html)
            self._size += len(html)
            return {'token': token, 'expires_at': int(time.time()) + GRANT_LIFETIME}

    def read(self, token):
        with self._lock:
            self._expire(time.monotonic())
            entry = self._entries.get(token)
            return entry[1] if entry else None


def wrapper_document(chat_origin, html=None):
    if html is None:
        message = 'This preview has expired or is unavailable. Open the visualization again from its chat.'
        frame = ''
    else:
        fragment = DOCUMENT_START.encode() + html + b'</body></html>'
        encoded = base64.b64encode(fragment).decode('ascii')
        message = 'Loading visualization…'
        frame = (
            '<iframe id="visualization" title="Interactive visualization" sandbox="allow-scripts" '
            f'referrerpolicy="no-referrer" data-src="data:text/html;base64,{encoded}"></iframe>'
        )
    script = WRAPPER_SCRIPT.replace('CHAT_ORIGIN', json.dumps(chat_origin))
    return f'''<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Codex visualization</title><style>
:root {{ color-scheme: light dark; font: 1rem system-ui, sans-serif }}
body {{ margin: 0 }} #status {{ position: absolute; margin: 1rem }}
#status:empty {{ display: none }}
#visualization {{ width: 100%; height: 100vh; border: 0; visibility: hidden }}
</style></head><body><p id="status" role="status">{message}</p>{frame}<script>{script}</script></body></html>'''.encode()


class LimitedThreads(socketserver.ThreadingMixIn):
    daemon_threads = True

    def __init__(self, *args):
        self._slots = threading.BoundedSemaphore(16)
        super().__init__(*args)

    def process_request(self, request, client_address):
        if not self._slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self._slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._slots.release()

    def handle_error(self, request, client_address):
        # The authorization token is an HTTP request target. Keep it out of logs.
        pass


class RequestHandler(BaseHTTPRequestHandler):
    timeout = 5
    server_version = 'CodexVisualizationPreview'
    sys_version = ''

    def log_message(self, format, *args):
        pass

    def reply(self, status, body=b'', content_type='text/plain; charset=utf-8', policy=None):
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('X-Content-Type-Options', 'nosniff')
        if policy is not None:
            self.send_header('Content-Security-Policy', policy)
            self.send_header('Permissions-Policy', 'camera=(), microphone=(), geolocation=(), payment=(), usb=()')
            self.send_header('Cross-Origin-Opener-Policy', 'same-origin')
        self.end_headers()
        self.wfile.write(body)


class PreviewHandler(RequestHandler):
    def do_GET(self):
        if self.headers.get_all('Host') != [self.server.public_host]:
            self.reply(HTTPStatus.NOT_FOUND)
            return
        if self.path == '/health':
            self.reply(HTTPStatus.OK, b'{"status":true}', 'application/json')
            return
        match = GRANT_PATH.fullmatch(self.path)
        if match is None:
            self.reply(HTTPStatus.NOT_FOUND)
            return
        html = self.server.grants.read(match[1])
        self.reply(
            HTTPStatus.OK if html is not None else HTTPStatus.NOT_FOUND,
            wrapper_document(self.server.chat_origin, html),
            'text/html; charset=utf-8',
            f'{WRAPPER_POLICY}; frame-ancestors {self.server.chat_origin}',
        )

    def do_POST(self):
        self.reply(HTTPStatus.NOT_FOUND)


class GrantHandler(RequestHandler):
    def do_POST(self):
        if self.path != '/grants':
            self.reply(HTTPStatus.NOT_FOUND)
            return
        lengths = self.headers.get_all('Content-Length', [])
        if self.headers.get_all('Transfer-Encoding') or len(lengths) != 1 or not re.fullmatch(
            r'[0-9]{1,7}', lengths[0]
        ):
            self.reply(HTTPStatus.BAD_REQUEST)
            return
        length = int(lengths[0])
        if length > MAX_HTML_BYTES:
            self.reply(HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
            return
        content_types = self.headers.get_all('Content-Type', [])
        if len(content_types) != 1 or content_types[0].lower() not in ('text/html', 'text/html; charset=utf-8'):
            self.reply(HTTPStatus.UNSUPPORTED_MEDIA_TYPE)
            return
        html = self.rfile.read(length)
        if not html or len(html) != length:
            self.reply(HTTPStatus.BAD_REQUEST)
            return
        try:
            html.decode('utf-8')
        except UnicodeDecodeError:
            self.reply(HTTPStatus.BAD_REQUEST)
            return
        grant = self.server.grants.add(html)
        if grant is None:
            self.reply(HTTPStatus.SERVICE_UNAVAILABLE)
            return
        self.reply(HTTPStatus.CREATED, json.dumps(grant).encode(), 'application/json')

    def do_GET(self):
        if self.path == '/health':
            self.reply(HTTPStatus.OK, b'{"status":true}', 'application/json')
        else:
            self.reply(HTTPStatus.NOT_FOUND)


class PreviewServer(LimitedThreads, HTTPServer):
    def __init__(self, address, grants, public_origin, chat_origin):
        self.grants = grants
        self.public_host = urlsplit(public_origin).netloc
        self.chat_origin = chat_origin
        super().__init__(address, PreviewHandler)


class GrantServer(LimitedThreads, socketserver.UnixStreamServer):
    def __init__(self, path, grants):
        self.grants = grants
        super().__init__(str(path), GrantHandler)


@contextmanager
def grant_listener(path, grants):
    # Only the service and explicitly granted Chat group members can register HTML.
    previous_umask = os.umask(0o117)
    try:
        server = GrantServer(path, grants)
    finally:
        os.umask(previous_umask)
    original = path.lstat()
    try:
        with server:
            yield server
    finally:
        try:
            current = path.lstat()
            if (current.st_dev, current.st_ino) == (original.st_dev, original.st_ino):
                path.unlink()
        except FileNotFoundError:
            pass


def origin(value):
    if not re.fullmatch(r'https?://(?:[a-z0-9.-]+|\[[0-9a-f:]+\])(?::[0-9]+)?', value):
        raise argparse.ArgumentTypeError('Use an exact HTTP(S) origin without a path')
    try:
        parsed = urlsplit(value)
        port = parsed.port
    except ValueError as error:
        raise argparse.ArgumentTypeError('Invalid origin host or port') from error
    if port == 0 or (parsed.scheme, port) in (('http', 80), ('https', 443)):
        raise argparse.ArgumentTypeError('Omit default origin ports')
    if parsed.scheme == 'http' and parsed.hostname != 'localhost':
        try:
            loopback = ipaddress.ip_address(parsed.hostname).is_loopback
        except ValueError:
            loopback = False
        if not loopback:
            raise argparse.ArgumentTypeError('HTTP origins are limited to loopback development')
    return value


def interrupt(signum, frame):
    raise KeyboardInterrupt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--socket', required=True, type=Path)
    parser.add_argument('--listen-host', default='127.0.0.1', type=ipaddress.IPv4Address)
    parser.add_argument('--listen-port', required=True, type=int)
    parser.add_argument('--public-origin', required=True, type=origin)
    parser.add_argument('--chat-origin', required=True, type=origin)
    args = parser.parse_args()
    if not args.socket.is_absolute() or not args.listen_host.is_loopback or not 1 <= args.listen_port <= 65535:
        parser.error('Use an absolute socket path and a loopback listener with a valid port')
    if urlsplit(args.public_origin).hostname == urlsplit(args.chat_origin).hostname:
        parser.error('The preview and Chat must use distinct hosts')
    grants = Grants()
    signal.signal(signal.SIGTERM, interrupt)
    listen_address = (str(args.listen_host), args.listen_port)
    with PreviewServer(listen_address, grants, args.public_origin, args.chat_origin) as public:
        with grant_listener(args.socket, grants) as private:
            thread = threading.Thread(target=private.serve_forever, daemon=True)
            thread.start()
            try:
                public.serve_forever()
            except KeyboardInterrupt:
                pass
            finally:
                private.shutdown()
                thread.join()


if __name__ == '__main__':
    main()
