"""Wake the private Xfce Zotero session on an explicit, authorized library operation."""

import asyncio
import logging

import httpx

CONNECTOR = 'http://127.0.0.1:23119/connector/ping'
WAKE_SOCKET = '/run/rainy-zotero-wake.sock'
pending = None
log = logging.getLogger(__name__)


async def connector_ready(client):
    try:
        response = await client.get(CONNECTOR)
        return response.status_code == 200 and b'Zotero is running' in response.content
    except httpx.RequestError:
        return False


async def ensure_running():
    async with httpx.AsyncClient(trust_env=False, timeout=2) as client:
        if await connector_ready(client):
            return True
        try:
            async with asyncio.timeout(2):
                _, writer = await asyncio.open_unix_connection(WAKE_SOCKET)
                writer.close()
                await writer.wait_closed()
        except (OSError, TimeoutError):
            log.warning('Could not contact the private Zotero launch socket.')
            return False
        deadline = asyncio.get_running_loop().time() + 60
        while asyncio.get_running_loop().time() < deadline:
            await asyncio.sleep(0.5)
            if await connector_ready(client):
                return True
    log.warning('Zotero did not become ready in the private desktop session.')
    return False


def wake_desktop():
    global pending
    if pending is None or pending.done():
        pending = asyncio.create_task(ensure_running())
    return pending
