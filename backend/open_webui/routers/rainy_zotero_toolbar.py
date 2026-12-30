"""Chat-scoped, lazy access to the workspace owner's Zotero library."""

import asyncio
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from open_webui.env import ENABLE_FUNCTIONS
from open_webui.models.chats import Chats
from open_webui.models.functions import Functions
from open_webui.utils.auth import get_verified_user
from open_webui.utils.machines import find_machine_connection, get_machine_url
from open_webui.routers.rainy_zotero_library.desktop_wake import wake_desktop
from open_webui.routers.rainy_zotero_library.rainy_zotero_attachments import valid_browser_request
from open_webui.routers.rainy_zotero_library.site_assets import load_query_config
from open_webui.routers.rainy_zotero_library.sync import sync_status


router = APIRouter(prefix='/rainy-zotero/chats')
PRIVATE = {'Cache-Control': 'private, no-store', 'Vary': 'Accept-Encoding, Cookie, Authorization'}
WORKSPACE = 'rainy-workspace'
ACTION_ID = 'rainy_zotero'
LOCAL_URLS = {'http://127.0.0.1:17861', 'http://localhost:17861', 'http://[::1]:17861'}
DATA = Path(__file__).resolve().parent / 'rainy_zotero_library'
PYTHON = Path.home() / '.local/share/zotero-cli/venv/bin/python'
KEY = re.compile('[23456789A-NP-Z]{8}')
EXAMPLE_SLOT = '<script id="example-passages" type="application/json">{"queries":[],"scopes":{}}</script>'
SITE_SLOT = '<script id="zotero-site" type="application/json">{}</script>'


class ReaderProcess:
    """Serialized JSON lines keep the WAL snapshot or the vector matrix warm."""

    def __init__(self):
        self.lock = asyncio.Lock()
        self.process = None

    async def stop(self):
        proc, self.process = self.process, None
        if proc:
            if proc.returncode is None:
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass
            await proc.wait()

    async def request(self, operation):
        async with self.lock:
            for attempt in range(2):
                try:
                    if self.process is None or self.process.returncode is not None:
                        self.process = await asyncio.create_subprocess_exec(
                            str(PYTHON),
                            '-IB',
                            str(DATA / 'live_library.py'),
                            stdin=asyncio.subprocess.PIPE,
                            stdout=asyncio.subprocess.PIPE,
                            limit=48 << 20,
                        )
                    async with asyncio.timeout(90):
                        self.process.stdin.write(json.dumps(operation).encode() + b'\n')
                        await self.process.stdin.drain()
                        line = await self.process.stdout.readline()
                    if not line:
                        raise EOFError
                    result = json.loads(line)
                except (EOFError, BrokenPipeError, ConnectionResetError, ValueError):
                    await self.stop()
                    if not attempt:
                        continue
                    raise HTTPException(503, '文库读取器暂不可用。') from None
                except BaseException:
                    await self.stop()
                    raise
                if 'error' in result:
                    raise ReaderError(result['error'])
                return result['result']


class ReaderError(Exception):
    pass


metadata = ReaderProcess()
semantic = ReaderProcess()
catalog_lock = asyncio.Lock()
version = None
catalog = None
template = None
format_id = None


async def require_access(chat_id: UUID, request: Request, user=Depends(get_verified_user)):
    if not ENABLE_FUNCTIONS or (ACTION_ID, True) not in await Functions.get_active_function_ids_by_type('action'):
        raise HTTPException(404)
    if not await Chats.has_chat_access(str(chat_id), user, permission='write'):
        raise HTTPException(403)
    connection = await find_machine_connection(user, WORKSPACE, request=request)
    if not connection or get_machine_url(connection) not in LOCAL_URLS:
        raise HTTPException(403)
    return user


@router.get('/{chat_id}', status_code=204, dependencies=[Depends(require_access)])
async def toolbar_available():
    return Response(status_code=204, headers=PRIVATE)


async def library(known, user_id, can_sync):
    global catalog, version, template, format_id
    async with catalog_lock:
        result = await metadata.request({'op': 'library', 'known': version})
        if 'catalog' in result:
            catalog, version = result['catalog'], result['revision']
        if template is None:
            panel = (DATA / 'panel.html').read_text(encoding='utf-8')
            _, examples = load_query_config()
            sample_data = json.dumps({'queries': examples, 'scopes': {}}, ensure_ascii=False).replace('<', '\\u003c')
            template = panel.replace(
                EXAMPLE_SLOT, f'<script id="example-passages" type="application/json">{sample_data}</script>', 1
            )
            storage = Path(os.getenv('RAINY_ZOTERO_STORAGE_DIR', Path.home() / 'Zotero/storage'))
            site = json.dumps({'storage': str(storage)}, ensure_ascii=False).replace('<', '\\u003c')
            template = template.replace(
                SITE_SLOT, f'<script id="zotero-site" type="application/json">{site}</script>', 1
            )
            format_id = hashlib.sha256(template.encode()).hexdigest()
        rev = hashlib.sha256(f'{user_id}:{version}:{format_id}:{can_sync}'.encode()).hexdigest()
        if known == rev:
            return {'revision': rev, 'unchanged': True}
        return {'revision': rev, 'catalog': catalog, 'html': template, 'can_sync': can_sync}


def cold_response(payload, accepts_gzip):
    body = json.dumps({'zotero': payload}, ensure_ascii=False, separators=(',', ':')).encode()
    headers = dict(PRIVATE)
    if accepts_gzip:
        body = gzip.compress(body, compresslevel=4, mtime=0)
        headers['Content-Encoding'] = 'gzip'
    return Response(body, media_type='application/json', headers=headers)


@router.post('/{chat_id}')
async def use_panel(operation: dict, request: Request, user=Depends(require_access)):
    if not valid_browser_request(request, 'RainyZoteroV1'):
        raise HTTPException(403, 'invalid_zotero_request')
    op = operation.get('op')
    try:
        if op == 'library' and set(operation) <= {'op', 'known'}:
            known = operation.get('known')
            if known is not None and (not isinstance(known, str) or not re.fullmatch('[0-9a-f]{64}', known)):
                raise HTTPException(400)
            wake_desktop()  # The catalog can be read while the desktop starts.
            result = await library(known, user.id, user.role == 'admin')
            if 'catalog' in result:
                gz = any(
                    re.fullmatch(r'gzip(?:\s*;\s*q=1(?:\.0*)?)?', enc.strip(), re.I)
                    for enc in request.headers.get('accept-encoding', '').split(',')
                )
                return await asyncio.to_thread(cold_response, result, gz)
        elif op in ('sync', 'sync-status') and set(operation) == {'op'}:
            if user.role != 'admin':
                raise HTTPException(403)
            result = sync_status(start=op == 'sync')
        elif op in ('list', 'tags'):
            expected = {'op', 'collection', 'query', 'page'} | (
                {'recursive', 'tags', 'sort'} if op == 'list' else {'text'}
            )
            if set(operation) != expected:
                raise HTTPException(400)
            c, q, pg = operation['collection'], operation['query'], operation['page']
            if (
                not isinstance(c, str)
                or not (c in ('library', 'unfiled') or KEY.fullmatch(c))
                or not isinstance(q, str)
                or len(q) > 1000
                or type(pg) is not int
                or not 0 <= pg <= 1_000_000
            ):
                raise HTTPException(400)
            if op == 'list':
                tags = operation['tags']
                if (
                    operation['sort'] not in ('added', 'title', 'year')
                    or type(operation['recursive']) is not bool
                    or not isinstance(tags, list)
                    or len(tags) > 100
                    or any(not isinstance(t, str) or len(t) > 1024 for t in tags)
                ):
                    raise HTTPException(400)
            elif not isinstance(operation['text'], str) or len(operation['text']) > 1000:
                raise HTTPException(400)
            result = await metadata.request(operation)
        elif (
            op == 'item'
            and set(operation) == {'op', 'key'}
            and isinstance(operation['key'], str)
            and KEY.fullmatch(operation['key'])
        ):
            result = await metadata.request(operation)
        elif (
            op == 'attachment'
            and set(operation) == {'op', 'key'}
            and isinstance(operation['key'], str)
            and KEY.fullmatch(operation['key'])
        ):
            from open_webui.routers.rainy_zotero_library.rainy_zotero_attachments import ensure_pdf

            if not await asyncio.shield(wake_desktop()):
                raise ReaderError('zotero_unavailable')
            reply = await ensure_pdf(operation['key'])
            result = json.loads(reply.body)
            if 'error' in result:
                raise ReaderError(result['error'])
        elif op == 'search' and set(operation) == {'op', 'query', 'collection'}:
            q, c = operation['query'], operation['collection']
            if not isinstance(q, str) or not 0 < len(q.strip()) <= 1000 or not isinstance(c, str) or len(c) > 16:
                raise HTTPException(400)
            if semantic.lock.locked():
                raise ReaderError('search_busy')
            result = await semantic.request(operation)
        else:
            raise HTTPException(400, '无法识别的文库操作。')
    except ReaderError as e:
        return JSONResponse({'zotero': None, 'error': str(e)}, headers=PRIVATE)
    except (OSError, TimeoutError):
        return JSONResponse({'zotero': None, 'error': 'panel_unavailable'}, status_code=503, headers=PRIVATE)
    return JSONResponse({'zotero': result}, headers=PRIVATE)
