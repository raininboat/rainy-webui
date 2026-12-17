"""Register on the workspace router, inheriting its machine and upload policies."""

import asyncio
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
import zlib

from fastapi import Depends, HTTPException, Request, Response
from open_webui.utils.auth import get_verified_user
from open_webui.utils.rainy_chat_attachments import Store, InboxUnavailable
from . import store as handwriting


def _save_copy(data, owner, machine_id, ink_id, exchange):
    # Reuse the normal authenticated inbox handoff without retaining a second chat attachment.
    with TemporaryDirectory(prefix='handwriting-') as directory:
        transfer = Store(Path(directory))
        item = transfer.put(BytesIO(data), f'手写-{ink_id[:10]}.{handwriting.image_format(data)}', owner, machine_id)
        return transfer.save_to_inbox(item.id, owner, machine_id, exchange)


def _save_upload(user_id, body, encoding):
    if encoding == 'gzip':
        # Bound expansion before parsing R2. Reject extra members and truncated streams.
        decoder = zlib.decompressobj(wbits=31)
        body = decoder.decompress(body, handwriting.MAX_RASTER + 1)
        if len(body) > handwriting.MAX_RASTER:
            raise HTTPException(413, '手写图过大，请分张发送。')
        if not decoder.eof or decoder.unused_data:
            raise ValueError('gzip')
    return handwriting.save_drawing(user_id, body.decode('ascii'))


def register(router, authorize_machine, require_upload_permission, exchange):
    @router.post('/{machine_id}/handwriting', status_code=201)
    async def upload_handwriting(request: Request, machine_id: str, user=Depends(get_verified_user)):
        await authorize_machine(request, user, machine_id)
        await require_upload_permission(user)
        if request.headers.get('content-type', '').split(';', 1)[0].strip().lower() != 'application/octet-stream':
            raise HTTPException(415, '请选择手写画布。')
        encoding = request.headers.get('content-encoding', 'identity').strip().lower()
        if encoding not in ('identity', 'gzip'):
            raise HTTPException(415, '不支持的手写图编码。')
        body = bytearray()
        async for part in request.stream():
            if len(body) + len(part) > handwriting.MAX_RASTER:
                raise HTTPException(413, '手写图过大，请分张发送。')
            body.extend(part)
        await handwriting.reclaim_drawings()
        try:
            return await asyncio.to_thread(_save_upload, user.id, body, encoding)
        except (ValueError, zlib.error) as exc:
            raise HTTPException(400, '手写图数据无效，请检查画布。') from exc
        except handwriting.OutOfSpace as exc:
            raise HTTPException(507, '手写空间不足，请先导出需要的手写图并清理旧消息。') from exc
        except OSError as exc:
            raise HTTPException(503, '手写图暂时无法保存，请重试。') from exc

    @router.get('/{machine_id}/handwriting/{ink_id}')
    async def get_handwriting(request: Request, machine_id: str, ink_id: str, user=Depends(get_verified_user)):
        await authorize_machine(request, user, machine_id)
        data = await asyncio.to_thread(handwriting.read_drawing, user.id, ink_id)
        if data is None:
            raise HTTPException(404, '找不到手写图。')
        return Response(
            data,
            media_type=f'image/{handwriting.image_format(data)}',
            headers={
                'Cache-Control': 'private, no-store',
                'X-Content-Type-Options': 'nosniff',
            },
        )

    @router.post('/{machine_id}/handwriting/{ink_id}/save')
    async def save_handwriting(request: Request, machine_id: str, ink_id: str, user=Depends(get_verified_user)):
        await authorize_machine(request, user, machine_id)
        await require_upload_permission(user)
        if request.headers.get('content-type', '').split(';', 1)[0].strip().lower() != 'application/json':
            raise HTTPException(415, '存入收件箱需要 JSON 请求。')
        data = await asyncio.to_thread(handwriting.read_drawing, user.id, ink_id)
        if data is None:
            raise HTTPException(404, '找不到手写图。')
        try:
            path = await asyncio.to_thread(_save_copy, data, user.id, machine_id, ink_id, exchange)
        except (InboxUnavailable, OSError) as exc:
            raise HTTPException(503, '暂时无法存入收件箱，请稍后重试。') from exc
        return {'name': path.name, 'path': str(path)}
