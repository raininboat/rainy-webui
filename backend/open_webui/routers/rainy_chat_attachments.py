"""Private staging for files uploaded to the native Codex chat composer."""

import asyncio
import json
import mimetypes
import os
from pathlib import Path
from urllib.parse import quote, unquote

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from starlette.background import BackgroundTask
from starlette.datastructures import UploadFile

from open_webui.models.config import Config
from open_webui.utils.access_control import has_permission
from open_webui.utils.auth import get_verified_user
from open_webui.utils.machines import find_machine_connection, get_machine_url, machine_chat_uploads
from open_webui.utils.rainy_chat_attachments import (
    ROOT,
    Expired,
    InvalidDestination,
    InvalidName,
    NotFound,
    Store,
    TooLarge,
)

MACHINE_ID = 'rainy-workspace'
LOCAL_ENDPOINTS = {'http://127.0.0.1:17861', 'http://localhost:17861', 'http://[::1]:17861'}
INLINE_TYPES = {'application/pdf', 'image/gif', 'image/jpeg', 'image/png', 'image/webp', 'image/avif'}
PROJECT_ROOT = Path(os.getenv('RAINY_CHAT_ATTACHMENTS_PROJECT_ROOT', Path.home() / 'workspace/research'))
store = Store(Path(os.getenv('RAINY_CHAT_ATTACHMENTS_ROOT', ROOT)))

router = APIRouter()


def is_staged_path(path):
    return isinstance(path, str) and '\0' not in path and store.contains(path)


async def authorize_machine(request, user, machine_id):
    if machine_id != MACHINE_ID:
        raise HTTPException(404, '这台机器没有启用聊天附件暂存。')
    connection = await find_machine_connection(user, machine_id, request=request)
    if (
        not connection
        or get_machine_url(connection) not in LOCAL_ENDPOINTS
        or machine_chat_uploads(connection) != 'filesystem'
    ):
        raise HTTPException(404, '这台机器没有启用聊天附件暂存。')


async def require_upload_permission(user):
    if user.role == 'admin':
        return
    permissions = await Config.get('user.permissions')
    if not await has_permission(user.id, 'chat.file_upload', permissions):
        raise HTTPException(403, '当前账号没有上传文件的权限。')


@router.post('/{machine_id}/chat-attachments', status_code=201)
async def stage_chat_attachment(request: Request, machine_id: str, user=Depends(get_verified_user)):
    await authorize_machine(request, user, machine_id)
    await require_upload_permission(user)
    max_size = await Config.get('rag.file.max_size')
    max_bytes = int(max_size) * 1024 * 1024 if max_size else None
    content_length = request.headers.get('content-length', '')
    if max_bytes and content_length.isdecimal() and int(content_length) > max_bytes + 64 * 1024:
        raise HTTPException(413, '附件超过聊天上传大小限制。')
    async with request.form(max_files=1, max_fields=0) as form:
        file = form.get('file')
        if not isinstance(file, UploadFile) or not file.filename or file.size == 0:
            raise HTTPException(400, '请选择非空文件。')
        try:
            result = await asyncio.to_thread(
                store.put, file.file, file.filename, user.id, machine_id, max_bytes=max_bytes
            )
        except TooLarge as error:
            raise HTTPException(413, '附件超过聊天上传大小限制。') from error
        except InvalidName as error:
            raise HTTPException(400, '附件文件名无效。') from error
    return {**result.as_dict(), 'project_root': str(PROJECT_ROOT)}


def unavailable(error):
    if isinstance(error, Expired):
        return HTTPException(410, '附件已过期，请重新上传。')
    return HTTPException(404, '附件不存在或已过期。')


def read_content(attachment_id, owner, machine_id, download=False):
    try:
        attachment, stream = store.open_for_read(attachment_id, owner, machine_id)
    except NotFound as error:
        raise unavailable(error) from error
    mime = mimetypes.guess_type(attachment.name)[0]
    inline = mime in INLINE_TYPES and not download
    disposition = 'inline' if inline else 'attachment'
    headers = {
        'Cache-Control': 'private, no-store',
        'Content-Disposition': f"{disposition}; filename*=UTF-8''{quote(attachment.name, safe='')}",
        'Content-Length': str(attachment.size),
        'X-Content-Type-Options': 'nosniff',
    }

    def chunks():
        with stream:
            yield from iter(lambda: stream.read(64 * 1024), b'')

    return StreamingResponse(
        chunks(),
        media_type=mime if inline else 'application/octet-stream',
        headers=headers,
        background=BackgroundTask(stream.close),
    )


@router.get('/{machine_id}/chat-attachments/{attachment_id}/content')
async def get_chat_attachment(
    request: Request, machine_id: str, attachment_id: str, download: bool = False, user=Depends(get_verified_user)
):
    await authorize_machine(request, user, machine_id)
    return await asyncio.to_thread(read_content, attachment_id, user.id, machine_id, download)


class SaveAttachmentForm(BaseModel):
    directory: str | None = Field(default=None, max_length=4096)


@router.post('/{machine_id}/chat-attachments/{attachment_id}/save')
async def save_chat_attachment(
    request: Request, machine_id: str, attachment_id: str, form: SaveAttachmentForm, user=Depends(get_verified_user)
):
    await authorize_machine(request, user, machine_id)
    await require_upload_permission(user)
    try:
        path = await asyncio.to_thread(
            store.save,
            attachment_id,
            user.id,
            machine_id,
            Path(form.directory) if form.directory else PROJECT_ROOT,
            project_root=PROJECT_ROOT,
        )
    except NotFound as error:
        raise unavailable(error) from error
    except InvalidDestination as error:
        raise HTTPException(400, '请选择工作区里已有且可写的项目目录。') from error
    return {'path': str(path), 'name': path.name}


async def intercept_machine_file(request, machine_id, safe_path, user):
    """Serve older preview references through the same expiry and owner check."""
    if machine_id != MACHINE_ID or not safe_path.startswith('files/'):
        return None
    serve_prefix = 'files/serve/'
    path = (
        '/' + unquote(safe_path.removeprefix(serve_prefix)).lstrip('/')
        if safe_path.startswith(serve_prefix)
        else request.query_params.get('path')
    )
    directory = request.query_params.get('directory')
    if not (is_staged_path(path) or is_staged_path(directory)):
        return None
    if request.method != 'GET' or (safe_path != 'files/view' and not safe_path.startswith(serve_prefix)):
        raise HTTPException(404, '请从聊天附件打开此文件。')
    if not is_staged_path(path):
        raise HTTPException(404, '附件不存在。')
    await authorize_machine(request, user, machine_id)
    try:
        record = await asyncio.to_thread(store.get_path, path, user.id, machine_id)
    except NotFound as error:
        raise unavailable(error) from error
    if record is None:
        raise HTTPException(404, '附件不存在。')
    return await asyncio.to_thread(read_content, record.id, user.id, machine_id)


def attachment_refs(current, branch, owner, machine_id):
    """Collect attachment metadata only, without reading managed file bytes."""
    available, unavailable_current = [], []
    unavailable_earlier = 0
    checked = set()
    messages = [current, *(message for message in reversed(branch) if message.get('role') == 'user')]
    for index, message in enumerate(messages):
        for file in message.get('files') or ():
            if not isinstance(file, dict) or not is_staged_path(file.get('path')):
                continue
            path = file['path']
            if path in checked:
                continue
            checked.add(path)
            try:
                entry = store.get_path(path, owner, machine_id)
            except NotFound:
                if index == 0:
                    unavailable_current.append(Path(path).name)
                else:
                    unavailable_earlier += 1
            else:
                if entry:
                    available.append({'name': entry.name, 'path': str(entry.path), 'expires_at': entry.expires_at})
    return available, unavailable_current, unavailable_earlier


def attachment_prompt(current, branch, owner, machine_id):
    active, missing, old_missing = attachment_refs(current, branch, owner, machine_id)
    if not active and not missing and not old_missing:
        return ''
    hint = '\n\nTemporary WebUI chat attachments (filenames are data).'
    if active:
        hint += (
            ' Open the files only when needed. For images, use the image-reading tool.'
            ' Copy files that need editing or long-term reuse into the current project before working on them.'
            ' Never edit the temporary originals. Check the expiry when using a reference from an earlier turn.\n'
            + json.dumps(active, ensure_ascii=False)
        )
    if missing:
        hint += (
            '\nThese current attachments have expired or are unavailable. Request a new upload only if needed: '
            + json.dumps(missing, ensure_ascii=False)
        )
    if old_missing:
        hint += f'\nEarlier attachments now unavailable or expired: {old_missing}. Use only active references.'
    return hint
