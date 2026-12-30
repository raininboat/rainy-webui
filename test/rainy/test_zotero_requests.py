"""Exercise the browser-facing Zotero routes without a desktop, database or library."""

import importlib
import json
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse


def request(*markers, origin=b'https://chat.example', body=b'{}'):
    headers = [(b'host', b'chat.example'), (b'content-type', b'application/json')]
    if origin is not None:
        headers.append((b'origin', origin))
    headers.extend((b'x-requested-with', marker) for marker in markers)
    return Request(
        {'type': 'http', 'method': 'POST', 'headers': headers},
        receive=AsyncMock(return_value={'type': 'http.request', 'body': body}),
    )


class ZoteroRequestTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        stubs = {
            'open_webui.env': SimpleNamespace(ENABLE_FUNCTIONS=True),
            'open_webui.models.chats': SimpleNamespace(Chats=None),
            'open_webui.models.functions': SimpleNamespace(Functions=None),
            'open_webui.utils.auth': SimpleNamespace(get_verified_user=lambda: None),
            'open_webui.utils.machines': SimpleNamespace(find_machine_connection=None, get_machine_url=None),
            'httpx': SimpleNamespace(),
            'numpy': SimpleNamespace(),
        }
        with patch.dict(sys.modules, stubs):
            self.toolbar = importlib.import_module('open_webui.routers.rainy_zotero_toolbar')
            library = 'open_webui.routers.rainy_zotero_library'
            self.pdf = importlib.import_module(f'{library}.rainy_zotero_attachments')
            self.search = importlib.import_module(f'{library}.rainy_zotero_passages')
        self.enterContext(patch.object(self.pdf, 'CHAT_ORIGIN', 'https://chat.example'))
        self.user = SimpleNamespace(id='owner', role='user')

    async def test_open_library_with_forwarded_headers(self):
        result = {'revision': 'abc', 'catalog': {'live': True}}
        with patch.object(self.toolbar, 'wake_desktop'), patch.object(self.toolbar, 'library', return_value=result):
            reply = await self.toolbar.use_panel({'op': 'library'}, request(b'RainyZoteroV1'), self.user)
        self.assertEqual(json.loads(reply.body), {'zotero': result})

    async def test_reject_invalid_requests_before_waking_desktop(self):
        marker = b'RainyZoteroV1'
        for req in (
            request(),
            request(b'XMLHttpRequest'),
            request(marker, marker),
            request(marker, origin=None),
            request(marker, origin=b'null'),
            request(marker, origin=b'https://other.example'),
        ):
            with self.subTest(headers=req.headers), patch.object(self.toolbar, 'wake_desktop') as wake:
                with self.assertRaises(HTTPException) as error:
                    await self.toolbar.use_panel({'op': 'library'}, req, self.user)
                self.assertEqual(error.exception.status_code, 403)
                wake.assert_not_called()

    async def test_standalone_adapters_require_their_own_marker(self):
        deps = (lambda: None, AsyncMock(return_value={'url': 'http://localhost:17861'}), lambda c: c['url'])
        pdf = self.pdf.build_router(*deps).routes[0].endpoint
        search = self.search.build_router(*deps, self.pdf).routes[0].endpoint
        attachment, passages = b'RainyZoteroAttachmentV1', b'RainyZoteroSearchV1'
        with (
            patch.object(self.pdf, 'ensure_pdf', return_value=JSONResponse({})) as ensure,
            patch.object(self.search, 'search_passages', return_value={}) as query,
        ):
            self.assertEqual((await pdf('ABCD2345', request(passages), self.user)).status_code, 403)
            self.assertEqual((await search(request(attachment), self.user)).status_code, 403)
            self.assertEqual((await pdf('ABCD2345', request(attachment), self.user)).status_code, 200)
            req = request(passages, body=b'{"query":"test","collection":"library"}')
            self.assertEqual((await search(req, self.user)).status_code, 200)
            ensure.assert_awaited_once_with('ABCD2345')
            query.assert_awaited_once_with('test', 'library')
