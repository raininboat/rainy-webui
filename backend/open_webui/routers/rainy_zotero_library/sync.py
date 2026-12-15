"""Run a desktop Zotero sync followed by the same index job as the timer."""

import asyncio
import logging
import os
from pathlib import Path
import re

import httpx

from open_webui.routers.rainy_zotero_library.desktop_wake import wake_desktop


log = logging.getLogger(__name__)
SYNC_URL = 'http://127.0.0.1:23119/rainy/library/sync'
INDEX_UNIT = 'rainy-zotero-index.service'
task = None
state = 'idle'


def token_path():
    storage = Path(os.getenv('RAINY_ZOTERO_STORAGE_DIR', Path.home() / 'Zotero/storage'))
    return storage.parent / '.rainy-webui-sync-token'


async def systemctl(*arguments):
    runtime = f'/run/user/{os.getuid()}'
    process = await asyncio.create_subprocess_exec(
        '/usr/bin/systemctl',
        '--user',
        *arguments,
        INDEX_UNIT,
        stdout=asyncio.subprocess.PIPE,
        env=os.environ | {'XDG_RUNTIME_DIR': runtime, 'DBUS_SESSION_BUS_ADDRESS': f'unix:path={runtime}/bus'},
    )
    stdout, _ = await process.communicate()
    if process.returncode:
        raise RuntimeError(f'Zotero index unit command failed with status {process.returncode}')
    return stdout.decode().strip()


async def run_sync(token):
    global state
    try:
        if not await asyncio.shield(wake_desktop()):
            state = 'zotero_unavailable'
            return
        timeout = httpx.Timeout(1200, connect=3)
        async with httpx.AsyncClient(timeout=timeout, trust_env=False, follow_redirects=False) as client:
            reply = await client.post(SYNC_URL, json={}, headers={'X-Rainy-Zotero-Sync': token})
        if reply.status_code in (403, 404, 405, 501):
            state = 'sync_addon_unavailable'
            return
        if reply.status_code == 409 and reply.json() == {'error': 'desktop_text_pending'}:
            state = 'desktop_text_pending'
            return
        payload = reply.json() if reply.status_code == 200 else None
        if not isinstance(payload, dict) or payload.get('synced') is not True:
            state = 'desktop_sync_failed'
            return
    except (httpx.HTTPError, ValueError):
        log.warning('Could not complete the desktop Zotero sync.', exc_info=True)
        state = 'desktop_sync_failed'
        return

    state = 'indexing'
    try:
        running = await systemctl('show', '--property=ActiveState', '--value')
        await systemctl('start')
        if running in ('activating', 'active'):
            # A timer run that already read Zotero before the sync may have
            # absorbed our first start request. Ensure a fresh run follows it.
            await systemctl('start')
    except (OSError, RuntimeError):
        log.warning('Could not complete the Zotero index update.', exc_info=True)
        state = 'index_failed'
        return
    state = 'done'


def sync_status(start=False):
    global task, state
    if start and (task is None or task.done()):
        try:
            token = token_path().read_text(encoding='ascii').strip()
        except (OSError, ValueError):
            token = ''
        if not re.fullmatch('[0-9a-f]{64}', token):
            state = 'sync_addon_unavailable'
        else:
            state = 'syncing'
            task = asyncio.create_task(run_sync(token))
    return {'state': state}
