"""Authenticated, same-origin adapter for this workspace's Zotero PDF plugin."""

import asyncio
import json
import os
import re
import unicodedata
from urllib.parse import urlsplit

import httpx
from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse


MACHINE = 'rainy-workspace'
LOCAL_MACHINES = {'http://localhost:17861', 'http://127.0.0.1:17861', 'http://[::1]:17861'}
CHAT_ORIGIN = os.getenv('RAINY_WEBUI_ORIGIN', '').rstrip('/')
ADDON_URL = 'http://127.0.0.1:23119/rainy/attachments/ensure'
KEY = re.compile(r'[23456789A-NP-Z]{8}', re.ASCII)
REPLY_HEADERS = {'Cache-Control': 'no-store', 'X-Rainy-Attachment-Adapter': '1'}


def same_origin(request):
    origins = request.headers.getlist('origin')
    if len(origins) != 1 or (CHAT_ORIGIN and origins[0] != CHAT_ORIGIN):
        return False
    try:
        origin = urlsplit(origins[0])
        port = origin.port
    except ValueError:
        return False
    if (
        origin.scheme not in {'http', 'https'}
        or not origin.hostname
        or origin.username is not None
        or origin.path
        or origin.query
        or origin.fragment
    ):
        return False
    hosts = {origin.netloc.lower()}
    if port is None:
        default_port = 443 if origin.scheme == 'https' else 80
        hosts.add(f'{origin.netloc.lower()}:{default_port}')
    return request.headers.get('host', '').lower() in hosts


def valid_browser_request(request, marker):
    # The SSO relay forwards X-Requested-With and reserves X-Rainy-* for internal traffic.
    return request.headers.getlist('x-requested-with') == [marker] and same_origin(request)


def response(status, payload):
    return JSONResponse(status_code=status, content=payload, headers=REPLY_HEADERS)


def error(status, code):
    return response(status, {'error': code})


def pdf_filename(value):
    if not isinstance(value, str) or len(value) <= 4 or not value.lower().endswith('.pdf'):
        return False
    if '/' in value or '\\' in value or any(unicodedata.category(c) in {'Cc', 'Cs'} for c in value):
        return False
    return len(value.encode('utf-8')) <= 255


async def ensure_pdf(key):
    """Send only the validated item identifier and a fixed native-request marker."""
    try:
        async with (
            asyncio.timeout(95),
            httpx.AsyncClient(trust_env=False, follow_redirects=False, timeout=httpx.Timeout(90, connect=3)) as client,
        ):
            async with client.stream(
                'POST',
                ADDON_URL,
                json={'key': key},
                headers={'X-Rainy-Zotero-Request': 'attachment-v1'},
            ) as upstream:
                status = upstream.status_code
                content = bytearray()
                async for chunk in upstream.aiter_bytes():
                    if len(content) + len(chunk) > 8192:
                        return error(502, 'unexpected_zotero_response')
                    content.extend(chunk)
    except (TimeoutError, httpx.TimeoutException):
        return error(504, 'download_timeout')
    except httpx.RequestError:
        return error(503, 'zotero_unavailable')

    try:
        body = json.loads(content)
    except (ValueError, UnicodeError, RecursionError):
        body = None
    if status == 404:
        if isinstance(body, dict) and body.get('error') == 'attachment_unavailable':
            return error(404, 'attachment_unavailable')
        # Zotero's built-in server also returns 404 when the plugin endpoint is absent.
        return error(503, 'addon_unavailable')
    if isinstance(body, dict):
        if (status, body.get('error')) in ((409, 'webdav_unavailable'), (503, 'download_failed')):
            return error(status, body['error'])
        if status == 200 and body.get('key') == key and pdf_filename(body.get('filename')):
            return response(200, {'key': key, 'filename': body['filename']})
    return error(502, 'unexpected_zotero_response')


def build_router(verified_user, find_connection, machine_url):
    """Use the same user dependency and machine ACL resolver as the machine proxy."""
    router = APIRouter()

    @router.post('/rainy-workspace/zotero/attachments/{key}/ensure', include_in_schema=False)
    async def ensure_attachment(key: str, request: Request, user=Depends(verified_user)):
        if not valid_browser_request(request, 'RainyZoteroAttachmentV1'):
            return error(403, 'same_origin_required')
        if not KEY.fullmatch(key):
            return error(400, 'invalid_key')
        connection = await find_connection(user, MACHINE, request=request)
        if not connection or machine_url(connection) not in LOCAL_MACHINES:
            return error(404, 'workspace_unavailable')
        return await ensure_pdf(key)

    return router
