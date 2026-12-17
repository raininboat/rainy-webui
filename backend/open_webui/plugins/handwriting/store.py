"""Private, message-owned handwriting. Only fixed-palette drawings can enter this store."""

import asyncio
import base64
from contextlib import contextmanager, suppress
import fcntl
import hashlib
from io import BytesIO
import logging
import os
import re
import stat
import time

from PIL import Image

from open_webui.utils.agents.codex_visualization_store import (
    MIN_CHAT_FREE_BYTES,
    data_path,
    open_private_directory,
    read_regular_file,
)

MAX_BYTES = 256 * 1024**2
MAX_IMAGE = 2 * 1024**2
MAX_RASTER = 1_070_000
INK_ID = re.compile('[0-9a-f]{64}')
NAME = re.compile(r'([0-9a-f]{64})\.([0-9a-f]{64})\.(?:webp|png)(\.upload)?')
log = logging.getLogger(__name__)

# Polymer R2. 160 tiles, 4 bits per pixel, five opacity levels per pen over white.
WIDTH, HEIGHT = 1600, 1000
TILE = 100
TILE_PIXELS = TILE * TILE
COLS, TILE_COUNT = WIDTH // TILE, WIDTH * HEIGHT // TILE_PIXELS
COLORS = bytes.fromhex('17313c bd3f32 1566c1')
# Index zero is erased paper. WebP and legacy PNG have the same exact
# white-paper colors so clients can recover opacity for annotation.
WHITE = b'\xff\xff\xff'
RASTER_PALETTE = WHITE + bytes(
    ((5 - level) * 255 + level * channel + 2) // 5
    for start in range(0, len(COLORS), 3)
    for level in range(1, 6)
    for channel in COLORS[start : start + 3]
)
HIGH = bytes(i >> 4 for i in range(256))
LOW = bytes(i & 15 for i in range(256))


def _decode_tile(text):
    if not 0 < len(text) <= 6668:
        raise ValueError('ink')
    data = base64.b64decode(text, validate=True)
    if not 2 <= len(data) <= 5001 or base64.b64encode(data).decode('ascii') != text:
        raise ValueError('ink')
    pixels = bytearray()
    if data[0] == 0 and len(data) == 5001:
        packed = data[1:]
        pixels = bytearray(TILE_PIXELS)
        pixels[::2] = packed.translate(HIGH)
        pixels[1::2] = packed.translate(LOW)
    elif data[0] == 1:
        pos = 1
        while pos < len(data):
            color, run = divmod(data[pos], 16)
            pos += 1
            if run == 15:
                if pos == len(data):
                    raise ValueError('ink')
                run += data[pos]
                pos += 1
            if len(pixels) + run + 1 > TILE_PIXELS:
                raise ValueError('ink')
            pixels.extend(bytes([color]) * (run + 1))
    if len(pixels) != TILE_PIXELS or pixels.count(0) == TILE_PIXELS:
        raise ValueError('ink')
    return pixels


def _decode_raster(ink):
    if not ink.startswith('R2|') or len(ink) > MAX_RASTER:
        raise ValueError('ink')
    parts = ink.split('|', TILE_COUNT + 1)
    if len(parts) > TILE_COUNT + 1:
        raise ValueError('ink')
    tiles = {}
    last = -1
    for part in parts[1:]:
        name, _, payload = part.partition(':')
        if not 1 <= len(name) <= 3 or not name.isascii() or not name.isdecimal():
            raise ValueError('ink')
        index = int(name)
        if str(index) != name or not last < index < TILE_COUNT:
            raise ValueError('ink')
        tiles[index] = _decode_tile(payload)
        last = index
    return tiles


def render_webp(ink: str) -> bytes:
    # Only encode validated R2 tiles. Clients cannot upload arbitrary image files here.
    drawing = _decode_raster(ink)
    pixels = bytearray(WIDTH * HEIGHT)
    for index, tile in drawing.items():
        y, x = divmod(index, COLS)
        offset = y * TILE * WIDTH + x * TILE
        for i in range(0, TILE_PIXELS, TILE):
            pixels[offset : offset + TILE] = tile[i : i + TILE]
            offset += WIDTH

    with Image.frombytes('P', (WIDTH, HEIGHT), bytes(pixels)) as image:
        image.putpalette(RASTER_PALETTE)
        output = BytesIO()
        image.save(output, format='WEBP', lossless=True, method=2)
        return output.getvalue()


def image_format(data):
    # Use only the verified server file, never the filename in a chat message.
    return 'png' if data.startswith(b'\x89PNG\r\n\x1a\n') else 'webp'


class OutOfSpace(Exception):
    pass


def _owner(user_id):
    return hashlib.sha256(user_id.encode()).hexdigest()


@contextmanager
def _directory(write=False):
    fd = open_private_directory(data_path('chat-handwriting'), create=write)
    try:
        if write:
            fcntl.flock(fd, fcntl.LOCK_EX)
        yield fd
    finally:
        os.close(fd)


def save_drawing(user_id, ink):
    data = render_webp(ink)
    if len(data) > MAX_IMAGE:
        raise ValueError('image')
    owner = _owner(user_id)
    # Identical retries, including partial batches, occupy one file per owner.
    ink_id = hashlib.sha256(owner.encode() + data).hexdigest()
    name = f'{owner}.{ink_id}.webp'
    # Only a Codex turn can promote a new upload to a sent image.
    staged = name + '.upload'
    with _directory(write=True) as fd:
        fs = os.fstatvfs(fd)
        used = 0
        exists = None
        with os.scandir(fd) as entries:
            for entry in entries:
                if entry.name.startswith(owner + '.') and NAME.fullmatch(entry.name):
                    info = entry.stat(follow_symlinks=False)
                    used += max(info.st_blocks * 512, info.st_size)
                    if entry.name in (name, staged):
                        exists = entry.name
        if exists:
            if read_regular_file(fd, exists, MAX_IMAGE) != data:
                raise OSError('Invalid handwriting record')
            os.utime(exists, dir_fd=fd, follow_symlinks=False)
        else:
            needed = ((len(data) + fs.f_frsize - 1) // fs.f_frsize) * fs.f_frsize
            if used + needed > MAX_BYTES or fs.f_bavail * fs.f_frsize < MIN_CHAT_FREE_BYTES + needed:
                raise OutOfSpace
            pending = '.pending'
            with suppress(FileNotFoundError):
                os.unlink(pending, dir_fd=fd)
            file_fd = os.open(
                pending,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                0o400,
                dir_fd=fd,
            )
            try:
                with os.fdopen(file_fd, 'wb') as out:
                    out.write(data)
                    out.flush()
                    os.fsync(out.fileno())
                os.rename(pending, staged, src_dir_fd=fd, dst_dir_fd=fd)
                os.fsync(fd)
            finally:
                with suppress(FileNotFoundError):
                    os.unlink(pending, dir_fd=fd)
            used += needed
    return {'ink_id': ink_id, 'size': len(data), 'used': used, 'limit': MAX_BYTES}


def read_drawing(user_id, ink_id, *, sent=False):
    if not isinstance(ink_id, str) or not INK_ID.fullmatch(ink_id):
        return None
    owner = _owner(user_id)
    try:
        with _directory(write=sent) as fd:
            if not sent:
                fcntl.flock(fd, fcntl.LOCK_SH)
            name = f'{owner}.{ink_id}.webp'
            # Last resort for the few previously sent PNGs. Only WebP is staged now.
            for path in (name, name + '.upload', f'{owner}.{ink_id}.png'):
                try:
                    data = read_regular_file(fd, path, MAX_IMAGE)
                except FileNotFoundError:
                    continue
                if not data or hashlib.sha256(owner.encode() + data).hexdigest() != ink_id:
                    return None
                if sent and path == name + '.upload':
                    os.rename(path, name, src_dir_fd=fd, dst_dir_fd=fd)
                return data
    except OSError:
        pass
    return None


def drawing_images(user_id, files, budget):
    images = []
    for file in files:
        if file.get('type') != 'handwriting':
            continue
        data = read_drawing(user_id, file.get('ink_id'), sent=True)
        if not data:
            raise ValueError('手写图不可用，请重新附上。')
        budget -= len(data)
        if budget < 0:
            raise ValueError('本次手写图过大，请分次发送。')
        images.append(f'data:image/{image_format(data)};base64,' + base64.b64encode(data).decode())
    return images, budget


async def referenced_ink(db):
    """Look across all branches, including forked chats with copied attachment references."""
    from sqlalchemy import select, Text, cast
    from open_webui.models.chat_messages import ChatMessage

    query = select(ChatMessage.files).where(
        ChatMessage.role == 'user', cast(ChatMessage.files, Text).contains('"ink_id"')
    )
    return {
        item['ink_id']
        for files in await db.scalars(query)
        for item in (files or [])
        if isinstance(item, dict) and item.get('type') == 'handwriting' and isinstance(item.get('ink_id'), str)
    }


def _candidates(after_delete, cutoff):
    with _directory() as fd, os.scandir(fd) as entries:
        result = {}
        for entry in entries:
            found = NAME.fullmatch(entry.name)
            if not found:
                continue
            with suppress(FileNotFoundError):
                info = entry.stat(follow_symlinks=False)
                if stat.S_ISREG(info.st_mode) and ((after_delete and not found[3]) or info.st_mtime < cutoff):
                    result[found[2]] = (entry.name, info.st_mtime_ns)
        return result


def _remove_unreferenced(candidates, live):
    with _directory(write=True) as fd:
        for key in candidates.keys() - live:
            name, version = candidates[key]
            with suppress(FileNotFoundError):
                if os.stat(name, dir_fd=fd, follow_symlinks=False).st_mtime_ns == version:
                    os.unlink(name, dir_fd=fd)


_last_sweep = 0.0


async def reclaim_drawings(*, after_delete=False):
    """After deletion check affected IDs immediately. Retry abandoned uploads on later writes."""
    global _last_sweep
    if not after_delete:
        if time.time() - _last_sweep < 3600:
            return
        _last_sweep = time.time()
    try:
        candidates = await asyncio.to_thread(_candidates, after_delete, time.time() - 86400)
        if not candidates:
            return
        from open_webui.internal.db import get_async_db_context

        async with get_async_db_context() as db:
            live = await referenced_ink(db)
        await asyncio.to_thread(_remove_unreferenced, candidates, live)
    except FileNotFoundError:
        pass
    except Exception:
        log.warning('Could not reclaim handwriting. Retrying on later uploads.', exc_info=True)
