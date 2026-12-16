"""Private snapshots owned by saved Codex replies."""

import asyncio
from contextlib import contextmanager, suppress
import fcntl
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import stat
import time

from open_webui.tools.visualizations import MAX_HTML_BYTES

log = logging.getLogger(__name__)

ARTIFACT_ID = re.compile(r'[0-9a-f]{32}', re.ASCII)
SNAPSHOT_NAME = re.compile(r'[0-9a-f]{64}\.[0-9a-f]{64}\.[0-9a-f]{32}', re.ASCII)
PENDING_SNAPSHOT = '.pending'
MAX_HEADER_BYTES = 4096
MAX_SNAPSHOTS = 512
MAX_STORE_BYTES = 64 * 1024**2
MIN_CHAT_FREE_BYTES = 512 * 1024**2
ORPHAN_GRACE_SECONDS = 300
SAFE_DIRECTORY_OPERATIONS = hasattr(os, 'O_DIRECTORY') and hasattr(os, 'O_NOFOLLOW') and os.scandir in os.supports_fd
DIRECTORY_FLAGS = os.O_RDONLY | getattr(os, 'O_DIRECTORY', 0) | getattr(os, 'O_NOFOLLOW', 0)
READ_FLAGS = os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0)


def data_path(name):
    from open_webui.env import DATA_DIR

    return Path(DATA_DIR) / name


def open_private_directory(path, *, create=False):
    if create:
        path.mkdir(mode=0o700, exist_ok=True)
    fd = os.open(path, DIRECTORY_FLAGS)
    info = os.fstat(fd)
    if info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) & 0o077:
        os.close(fd)
        raise PermissionError('The visualization directory is not private')
    return fd


def _store_path():
    return data_path('codex-visualizations')


@contextmanager
def _store_directory(*, create=False, lock=False):
    fd = open_private_directory(_store_path(), create=create)
    try:
        if lock:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield fd
    finally:
        os.close(fd)


def read_regular_file(directory_fd, name, limit):
    with os.fdopen(os.open(name, READ_FLAGS, dir_fd=directory_fd), 'rb') as stream:
        opened = os.fstat(stream.fileno())
        if not stat.S_ISREG(opened.st_mode) or opened.st_nlink != 1 or not 0 < opened.st_size <= limit:
            return None
        data = stream.read(limit + 1)
        finished = os.fstat(stream.fileno())
        if (
            len(data) != opened.st_size
            or finished.st_nlink != 1
            or opened.st_mtime_ns != finished.st_mtime_ns
            or opened.st_ctime_ns != finished.st_ctime_ns
        ):
            return None
        return data


def _scope_hash(identifier):
    return hashlib.sha256(json.dumps(identifier).encode()).hexdigest()


def _snapshot_name(chat_id, message_id, artifact_id):
    return f'{_scope_hash(chat_id)}.{_scope_hash(message_id)}.{artifact_id}'


def _header(chat_id, message_id):
    return json.dumps([chat_id, message_id]).encode('ascii') + b'\n'


def _rounded_bytes(size, block):
    return ((size + block - 1) // block) * block


def _keeps_chat_reserve(free, needed):
    return free.f_bavail * free.f_frsize >= MIN_CHAT_FREE_BYTES + needed and free.f_favail != 0


def _snapshots_to_replace(fd, name, size):
    free = os.fstatvfs(fd)
    block = free.f_frsize
    needed = _rounded_bytes(size, block)
    if needed > MAX_STORE_BYTES or not _keeps_chat_reserve(free, needed):
        return None
    used = needed
    count = 1
    snapshots = []
    with os.scandir(fd) as entries:
        for entry in entries:
            if entry.name == name:
                return None
            info = entry.stat(follow_symlinks=False)
            allocated = max(info.st_blocks * 512, _rounded_bytes(info.st_size, block))
            used += allocated
            count += 1
            if SNAPSHOT_NAME.fullmatch(entry.name) and stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
                snapshots.append((info.st_mtime_ns, entry.name, allocated))

    if count <= MAX_SNAPSHOTS and used <= MAX_STORE_BYTES:
        return []
    replaced = []
    for _, label, allocated in sorted(snapshots):
        replaced.append(label)
        count -= 1
        used -= allocated
        if count <= MAX_SNAPSHOTS and used <= MAX_STORE_BYTES:
            return replaced
    return None


def snapshot_space_available():
    try:
        try:
            with _store_directory() as fd:
                free = os.fstatvfs(fd)
        except FileNotFoundError:
            free = os.statvfs(_store_path().parent)
        return _keeps_chat_reserve(free, free.f_frsize)
    except OSError:
        return False


def save_visualization(chat_id, message_id, artifact_id, data):
    if not SAFE_DIRECTORY_OPERATIONS or not all(isinstance(value, str) and value for value in (chat_id, message_id)):
        return False
    header = _header(chat_id, message_id)
    if len(header) > MAX_HEADER_BYTES or not 0 < len(data) <= MAX_HTML_BYTES or not ARTIFACT_ID.fullmatch(artifact_id):
        return False
    if not data.decode('utf-8').strip():
        return False
    name = _snapshot_name(chat_id, message_id, artifact_id)
    with _store_directory(create=True, lock=True) as fd:
        # A previous process may have stopped before publishing its prepared snapshot.
        with suppress(FileNotFoundError):
            os.unlink(PENDING_SNAPSHOT, dir_fd=fd)
        replaced = _snapshots_to_replace(fd, name, len(header) + len(data))
        if replaced is None:
            return False
        file_fd = os.open(PENDING_SNAPSHOT, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o400, dir_fd=fd)
        try:
            with os.fdopen(file_fd, 'wb') as stream:
                stream.write(header)
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            for label in replaced:
                os.unlink(label, dir_fd=fd)
            os.rename(PENDING_SNAPSHOT, name, src_dir_fd=fd, dst_dir_fd=fd)
        finally:
            with suppress(FileNotFoundError):
                os.unlink(PENDING_SNAPSHOT, dir_fd=fd)
    return True


def read_visualization(chat_id, message_id, artifact_id):
    if not SAFE_DIRECTORY_OPERATIONS or not isinstance(artifact_id, str) or not ARTIFACT_ID.fullmatch(artifact_id):
        return None
    try:
        with _store_directory() as fd:
            name = _snapshot_name(chat_id, message_id, artifact_id)
            record = read_regular_file(fd, name, MAX_HEADER_BYTES + MAX_HTML_BYTES)
            header = _header(chat_id, message_id)
            if record is None or not record.startswith(header):
                return None
            html = record[len(header) :]
            html.decode('utf-8')
            return html if 0 < len(html) <= MAX_HTML_BYTES else None
    except (OSError, UnicodeError):
        return None


def _remove_chat_snapshots(chat_ids, message_ids):
    chats = {_scope_hash(chat_id) for chat_id in chat_ids}
    scopes = None if message_ids is None else {_scope_hash(mid) for mid in message_ids}
    with _store_directory(lock=True) as fd, os.scandir(fd) as entries:
        for entry in entries:
            if SNAPSHOT_NAME.fullmatch(entry.name):
                chat, message, _ = entry.name.split('.')
                if chat in chats and (scopes is None or message in scopes):
                    os.unlink(entry.name, dir_fd=fd)


async def remove_chat_visualizations(chat_ids, message_ids=None):
    if not chat_ids:
        return
    # Both private stores share the existing post-commit chat deletion hook.
    from open_webui.plugins.handwriting import after_delete

    await after_delete()
    try:
        await asyncio.to_thread(_remove_chat_snapshots, chat_ids, message_ids)
    except FileNotFoundError:
        pass
    except OSError:
        log.warning('Could not remove Codex visualization snapshots after deletion', exc_info=True)


def _snapshot_origin(fd, name):
    with os.fdopen(os.open(name, READ_FLAGS, dir_fd=fd), 'rb') as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            return None
        header = stream.readline(MAX_HEADER_BYTES + 1)
    if len(header) > MAX_HEADER_BYTES or not header.endswith(b'\n'):
        return None
    try:
        coordinates = json.loads(header)
        if not isinstance(coordinates, list) or len(coordinates) != 2:
            return None
        chat_id, message_id = coordinates
        artifact_id = name.rsplit('.', 1)[1]
        if (
            isinstance(chat_id, str)
            and isinstance(message_id, str)
            and name == _snapshot_name(chat_id, message_id, artifact_id)
        ):
            return chat_id, message_id, artifact_id
    except (ValueError, TypeError, RecursionError):
        pass
    return None


def snapshots_to_check(older_than):
    try:
        with _store_directory() as fd, os.scandir(fd) as entries:
            candidates = {}
            for entry in entries:
                pending = entry.name == PENDING_SNAPSHOT
                if pending or SNAPSHOT_NAME.fullmatch(entry.name):
                    with suppress(OSError):
                        info = entry.stat(follow_symlinks=False)
                        if info.st_mtime < older_than and stat.S_ISREG(info.st_mode):
                            candidates[entry.name] = None if pending else _snapshot_origin(fd, entry.name)
            return candidates
    except FileNotFoundError:
        return {}


def remove_orphan_snapshots(names, older_than):
    if not names:
        return
    with _store_directory(lock=True) as fd:
        for name in names:
            with suppress(FileNotFoundError):
                if os.stat(name, dir_fd=fd, follow_symlinks=False).st_mtime < older_than:
                    os.unlink(name, dir_fd=fd)


async def reclaim_orphan_visualizations():
    cutoff = time.time() - ORPHAN_GRACE_SECONDS
    candidates = await asyncio.to_thread(snapshots_to_check, cutoff)
    if not candidates:
        return

    from sqlalchemy import select

    from open_webui.internal.db import get_async_db_context
    from open_webui.models.chat_messages import ChatMessage
    from open_webui.models.chats import Chat

    message_ids = {f'{chat}-{message}' for chat, message, _ in filter(None, candidates.values())}
    saved = {}
    if message_ids:
        async with get_async_db_context() as db:
            result = await db.execute(
                select(ChatMessage.chat_id, ChatMessage.id, ChatMessage.output)
                .join(Chat, Chat.id == ChatMessage.chat_id)
                .where(ChatMessage.id.in_(message_ids), ChatMessage.role == 'assistant')
            )
            for chat_id, row_id, output in result:
                saved[chat_id, row_id] = {
                    item.get('id')
                    for item in (output or [])
                    if isinstance(item, dict)
                    and item.get('type') == 'codex_visualization'
                    and item.get('status') == 'completed'
                    and isinstance(item.get('id'), str)
                }
    orphans = []
    for name, origin in candidates.items():
        if origin is None:
            orphans.append(name)
        else:
            chat_id, message_id, artifact_id = origin
            if artifact_id not in saved.get((chat_id, f'{chat_id}-{message_id}'), ()):
                orphans.append(name)
    await asyncio.to_thread(remove_orphan_snapshots, orphans, cutoff)
