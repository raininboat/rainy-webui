"""Issue read-only grants for the immutable Visualize artifact on a saved reply."""

import asyncio
import os
import re
import time
from pathlib import Path
from urllib.parse import urlsplit

import aiohttp
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse

from open_webui.models.chats import Chats
from open_webui.utils.auth import get_verified_user

router = APIRouter()
TOKEN = re.compile(r'[A-Za-z0-9_-]{43}')


def preview_settings() -> tuple[str, Path] | None:
    origin = os.getenv('CODEX_VISUALIZE_ORIGIN', '')
    socket_path = Path(os.getenv('CODEX_VISUALIZE_SOCKET', ''))
    try:
        parsed = urlsplit(origin)
        host = parsed.hostname
        port = parsed.port
    except ValueError:
        return None
    if not host or parsed.username is not None or not socket_path.is_absolute():
        return None
    if host != '::1' and not re.fullmatch(r'[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?', host):
        return None
    if parsed.scheme != 'https' and not (parsed.scheme == 'http' and host in {'localhost', '127.0.0.1', '::1'}):
        return None
    authority = f'[{host}]' if ':' in host else host
    if port is not None and port != (443 if parsed.scheme == 'https' else 80):
        authority += f':{port}'
    if origin != f'{parsed.scheme}://{authority}' or origin == os.getenv('WEBUI_URL', '').rstrip('/'):
        return None
    return origin, socket_path


def preview_origin() -> str | None:
    settings = preview_settings()
    return settings[0] if settings else None


@router.get('/health', include_in_schema=False)
async def visualization_health():
    settings = preview_settings()
    if not settings:
        if os.getenv('CODEX_VISUALIZE_ORIGIN') or os.getenv('CODEX_VISUALIZE_SOCKET'):
            raise HTTPException(503, 'Visualization preview configuration is invalid.')
        return {'status': True, 'enabled': False}
    try:
        async with aiohttp.ClientSession(
            connector=aiohttp.UnixConnector(path=str(settings[1])), timeout=aiohttp.ClientTimeout(total=3)
        ) as client:
            async with client.get('http://preview/health', allow_redirects=False) as response:
                response.raise_for_status()
                if (await response.json())['status'] is not True:
                    raise ValueError('Invalid preview health response')
    except (aiohttp.ClientError, TimeoutError, ValueError, TypeError, KeyError):
        raise HTTPException(503, 'Visualization preview is unavailable.') from None
    return {'status': True, 'enabled': True}


@router.post('/{chat_id}/{message_id}/{artifact_id}/grant')
async def grant_visualization(chat_id: str, message_id: str, artifact_id: str, user=Depends(get_verified_user)):
    from open_webui.utils.agents.codex_visualizations import read_visualization

    if not await Chats.has_chat_access(chat_id, user):
        raise HTTPException(404, 'Visualization not found.')

    message = await Chats.get_message_by_id_and_message_id(chat_id, message_id)
    if not message or message.get('role') != 'assistant' or not any(
        isinstance(item, dict)
        and item.get('type') == 'codex_visualization'
        and item.get('status') == 'completed'
        and item.get('id') == artifact_id
        for item in (message.get('output') or [])
    ):
        raise HTTPException(404, 'Visualization not found.')

    settings = preview_settings()
    if not settings:
        raise HTTPException(503, 'Visualization preview is unavailable.')
    origin, socket_path = settings
    artifact = await asyncio.to_thread(read_visualization, chat_id, message_id, artifact_id)
    if artifact is None:
        raise HTTPException(404, 'Visualization not found.')

    try:
        async with aiohttp.ClientSession(
            connector=aiohttp.UnixConnector(path=str(socket_path)), timeout=aiohttp.ClientTimeout(total=5)
        ) as client:
            async with client.post(
                'http://preview/grants',
                data=artifact,
                headers={'Content-Type': 'text/html; charset=utf-8'},
                allow_redirects=False,
            ) as response:
                response.raise_for_status()
                grant = await response.json()
        token, expiry = grant['token'], grant['expires_at']
        now = time.time()
        if not isinstance(token, str) or not TOKEN.fullmatch(token) or type(expiry) not in (int, float):
            raise ValueError('Invalid preview grant')
        if not now < expiry <= now + 120:
            raise ValueError('Invalid preview expiry')
    except (aiohttp.ClientError, TimeoutError, ValueError, TypeError, KeyError):
        raise HTTPException(503, 'Visualization preview is unavailable.') from None

    return JSONResponse({'url': f'{origin}/v/{token}', 'expires_at': expiry}, headers={'Cache-Control': 'no-store'})
