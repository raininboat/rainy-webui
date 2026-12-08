"""Capture Visualize output from a co-located Codex turn."""

import asyncio
import fcntl
import itertools
import json
import logging
import os
import re
import shutil
import stat
import tempfile
import time
from contextlib import suppress
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

from open_webui.tools.visualizations import MAX_HTML_BYTES
from open_webui.utils.agents.codex_visualization_store import (
    DIRECTORY_FLAGS,
    ORPHAN_GRACE_SECONDS,
    SAFE_DIRECTORY_OPERATIONS,
    open_private_directory,
    read_regular_file,
    reclaim_orphan_visualizations,
    save_visualization,
    snapshot_space_available,
)
from open_webui.utils.rainy_chat_attachments import LOCAL_ENDPOINTS, MACHINE_ID

log = logging.getLogger(__name__)

MAX_BYTES = MAX_HTML_BYTES
MAX_STAGE_ENTRIES = 64
MAX_CAPTURES = 8
MAX_CARDS = 16
STAGING_ROOT = Path('/run/rainy/visualize')
MAX_STAGING_BYTES = 32 * 1024**2
MAX_STAGING_INODES = 2048
STAGING_FLAGS = os.ST_NOSUID | getattr(os, 'ST_NODEV', 0) | getattr(os, 'ST_NOEXEC', 0)
TURN_DIRECTORY = re.compile(r'turn-[a-z0-9_]{1,24}', re.ASCII)
HTML_NAME = re.compile(r'[a-z0-9][a-z0-9-]{0,127}\.html', re.ASCII)
REF_START = '\ue200visualize\ue202'
REFERENCE = re.compile(r' {0,3}' + REF_START + r'([^\r\n\ue201]{0,4096})\ue201[ \t]*\r?')
QUOTE_PREFIX = re.compile(r'^[ \t]*(?:>[ \t]*)*')
FENCE = re.compile(r'([-+*][ \t]+|[0-9]{1,9}[.)][ \t]+)?(`{3,}|~{3,})([^\r\n]*)\r?$')


def _bounded_staging_volume(fd, root):
    filesystem = os.fstatvfs(fd)
    return (
        os.fstat(fd).st_dev != root.parent.stat().st_dev
        and 0 < filesystem.f_blocks * filesystem.f_frsize <= MAX_STAGING_BYTES
        and 0 < filesystem.f_files <= MAX_STAGING_INODES
        and filesystem.f_flag & STAGING_FLAGS == STAGING_FLAGS
    )


def reclaim_stale_stages():
    try:
        directory_fd = open_private_directory(STAGING_ROOT)
    except FileNotFoundError:
        return
    try:
        if not _bounded_staging_volume(directory_fd, STAGING_ROOT):
            return
        cutoff = time.time() - ORPHAN_GRACE_SECONDS
        with os.scandir(directory_fd) as entries:
            for entry in entries:
                if not TURN_DIRECTORY.fullmatch(entry.name):
                    continue
                with suppress(OSError):
                    info = entry.stat(follow_symlinks=False)
                    if stat.S_ISDIR(info.st_mode) and info.st_mtime < cutoff:
                        fd = os.open(entry.name, DIRECTORY_FLAGS, dir_fd=directory_fd)
                        try:
                            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                            shutil.rmtree(entry.name, dir_fd=directory_fd)
                        finally:
                            os.close(fd)
    finally:
        os.close(directory_fd)


async def maintain_visualizations():
    while True:
        try:
            await asyncio.to_thread(reclaim_stale_stages)
        except OSError:
            log.warning('Could not reclaim Codex visualization staging', exc_info=True)
        try:
            await reclaim_orphan_visualizations()
        except Exception:
            log.warning('Could not reclaim Codex visualization snapshots', exc_info=True)
        await asyncio.sleep(60)


class VisualizationStage:
    def __init__(self, temporary, fd):
        self.temporary = temporary
        self.path = Path(temporary.name)
        self.fd = fd
        self.captures = 0

    @classmethod
    def for_transport(cls, transport):
        configured = os.getenv('CODEX_VISUALIZE_EXECUTOR_URL')
        endpoint_url = getattr(transport, 'url', None)
        if (
            not SAFE_DIRECTORY_OPERATIONS
            or getattr(transport, 'machine_id', None) != MACHINE_ID
            or getattr(transport, 'chat_uploads', None) != 'filesystem'
            or getattr(transport, 'service', None) != 'open_terminal'
            or endpoint_url not in ({configured} if configured else LOCAL_ENDPOINTS)
        ):
            return None
        try:
            endpoint = urlsplit(endpoint_url)
        except ValueError:
            return None
        if (
            endpoint.scheme != 'http'
            or endpoint.hostname not in {'127.0.0.1', 'localhost', '::1'}
            or endpoint.username
            or endpoint.password
            or endpoint.path
            or endpoint.query
            or endpoint.fragment
        ):
            return None
        temporary = None
        fd = None
        try:
            if not snapshot_space_available():
                return None
            root_fd = open_private_directory(STAGING_ROOT)
            try:
                filesystem = os.fstatvfs(root_fd)
                if (
                    not _bounded_staging_volume(root_fd, STAGING_ROOT)
                    or filesystem.f_bavail * filesystem.f_frsize < MAX_BYTES
                    or filesystem.f_favail < 2
                ):
                    return None
                temporary = tempfile.TemporaryDirectory(prefix='turn-', dir=STAGING_ROOT)
            finally:
                os.close(root_fd)
            fd = open_private_directory(temporary.name)
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return cls(temporary, fd)
        except OSError:
            if fd is not None:
                os.close(fd)
            if temporary is not None:
                with suppress(OSError):
                    temporary.cleanup()
            log.debug('Could not allocate bounded Codex visualization staging', exc_info=True)
            return None

    @property
    def instructions(self):
        return (
            'When the user requests Visualize or an interactive visualization, use the Visualize skill if available. '
            f'Write a self-contained interactive HTML fragment directly into {self.path} with a lowercase '
            'hyphenated ASCII name ending in .html. Open WebUI supports at most 256 KiB, SVG, CSS and classic inline '
            'JavaScript. Use only local controls and the bundled Chart.js (window.Chart) if needed. Do not use external '
            'assets, script modules, network calls or host APIs. In the final answer, place this reference on its own line, '
            f'replacing the placeholder with the absolute path of the fragment:\n{REF_START}{{"path":"<absolute artifact path>"}}\ue201'
        )

    def sandbox_policy(self, sandbox):
        if not isinstance(sandbox, dict) or sandbox.get('type') != 'workspaceWrite':
            return None
        roots = sandbox.get('writableRoots', [])
        if not isinstance(roots, list) or not all(isinstance(root, str) for root in roots):
            return None
        normalized = [Path(os.path.abspath(root)) for root in roots]
        if any(path != self.path.parent and self.path.parent.is_relative_to(path) for path in normalized):
            return None
        roots = [root for root, path in zip(roots, normalized) if not path.is_relative_to(self.path.parent)]
        return {**sandbox, 'writableRoots': [*roots, str(self.path)]}

    def registered_files(self):
        """Enumerate the newly allocated, flat staging directory before resolving a reference."""
        if self.captures >= MAX_CAPTURES:
            return set()
        with os.scandir(self.fd) as entries:
            bounded = list(itertools.islice(entries, MAX_STAGE_ENTRIES + 1))
            if len(bounded) > MAX_STAGE_ENTRIES:
                return set()
            return {
                entry.name
                for entry in bounded
                if HTML_NAME.fullmatch(entry.name) and entry.is_file(follow_symlinks=False)
            }

    def capture(self, registered_files, reference, chat_id, message_id, artifact_id):
        name = reference.rsplit('/', 1)[-1]
        if self.captures >= MAX_CAPTURES or name not in registered_files or reference != str(self.path / name):
            return False
        data = read_regular_file(self.fd, name, MAX_BYTES)
        if data is None:
            return False
        data.decode('utf-8')
        if not save_visualization(chat_id, message_id, artifact_id, data):
            return False
        self.captures += 1
        return True

    def close(self):
        try:
            self.temporary.cleanup()
        finally:
            os.close(self.fd)


class MarkdownFences:
    """Identify fenced literal blocks while recognizing standalone references."""

    def __init__(self):
        self.marker = ''
        self.quotes = 0
        self.container_indent = 0

    def is_literal(self, line):
        prefix = QUOTE_PREFIX.match(line)
        quotes = prefix[0].count('>')
        if quotes < self.quotes:
            self.marker, self.quotes = '', 0
        match = FENCE.fullmatch(line, prefix.end())
        indent = len(prefix[0].rsplit('>', 1)[-1].expandtabs(4))
        if self.marker:
            if (
                match
                and quotes == self.quotes
                and indent <= self.container_indent + 3
                and match[1] is None
                and match[2].startswith(self.marker)
                and not match[3].strip()
            ):
                self.marker, self.quotes = '', 0
            return True
        if match and (match[2][0] == '~' or '`' not in match[3]):
            self.marker, self.quotes = match[2], quotes
            self.container_indent = indent + len((match[1] or '').expandtabs(4))
            return True
        return False


def _references(text, offset):
    if REF_START not in text:
        return
    fences = MarkdownFences()
    start = 0
    for line in text.split('\n'):
        end = start + len(line)
        if not fences.is_literal(line) and end > offset and (match := REFERENCE.fullmatch(line)):
            yield start, end, match[1]
        start = end + 1


def visualization_parts(text, stage, chat_id, message_id, offset=0, *, card_limit=MAX_CARDS):
    """Yield text and cards from the completed native Codex message in the original order."""
    registered = None
    start = offset
    chunks = []
    for ref_start, ref_end, payload in _references(text, offset):
        if ref_start > start:
            chunks.append(text[start:ref_start])
        start = ref_end
        if card_limit <= 0:
            continue
        card_limit -= 1
        if chunks:
            yield ''.join(chunks)
            chunks.clear()
        artifact_id = uuid4().hex
        card = {'type': 'codex_visualization', 'id': artifact_id, 'status': 'unavailable'}
        try:
            payload = json.loads(payload)
        except (ValueError, RecursionError):
            payload = None
        if isinstance(payload, dict):
            title, mode, path = (payload.get(key) for key in ('title', 'mode', 'path'))
            if isinstance(title, str) and title.strip():
                card['title'] = title.strip()[:120]
            if mode == 'wide':
                card['mode'] = 'wide'
            if stage is not None and isinstance(path, str):
                if registered is None:
                    registered = set()
                    with suppress(OSError):
                        registered = stage.registered_files()
                with suppress(OSError, UnicodeError):
                    if stage.capture(registered, path, chat_id, message_id, artifact_id):
                        card['status'] = 'completed'
        yield card
    if start < len(text):
        chunks.append(text[start:])
    if chunks:
        yield ''.join(chunks)
