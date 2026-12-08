"""Return one registered Codex snapshot to the authenticated Chat renderer."""

import asyncio

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse

from open_webui.models.chats import Chats
from open_webui.tools.visualizations import render_visualization, visualization_libraries
from open_webui.utils.agents.codex_visualization_store import ARTIFACT_ID, read_visualization
from open_webui.utils.auth import get_verified_user

router = APIRouter()


@router.get('/{chat_id}/{message_id}/{artifact_id}')
async def get_visualization(chat_id: str, message_id: str, artifact_id: str, user=Depends(get_verified_user)):
    if not ARTIFACT_ID.fullmatch(artifact_id) or not await Chats.has_chat_access(chat_id, user):
        raise HTTPException(404, 'Visualization not found.')

    message = await Chats.get_message_by_id_and_message_id(chat_id, message_id)
    if not message or message.get('role') != 'assistant':
        raise HTTPException(404, 'Visualization not found.')
    card = next(
        (
            item
            for item in message.get('output') or []
            if isinstance(item, dict)
            and item.get('type') == 'codex_visualization'
            and item.get('status') == 'completed'
            and item.get('id') == artifact_id
        ),
        None,
    )
    if card is None:
        raise HTTPException(404, 'Visualization not found.')

    snapshot = await asyncio.to_thread(read_visualization, chat_id, message_id, artifact_id)
    if snapshot is None:
        raise HTTPException(410, 'The saved visualization is unavailable.', headers={'Cache-Control': 'no-store'})
    html = snapshot.decode('utf-8')
    title = card.get('title')
    title = (title.strip()[:160] if isinstance(title, str) else '') or 'Visualization'
    arguments = {'title': title, 'html': html, 'libraries': visualization_libraries(html)}
    if (await render_visualization(**arguments)).get('status') != 'accepted':
        raise HTTPException(422, 'Visualization arguments are incomplete or invalid.')
    return JSONResponse(
        arguments,
        headers={'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff'},
    )
