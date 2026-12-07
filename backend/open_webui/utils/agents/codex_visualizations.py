"""Capture Visualize output from a co-located Codex turn."""

import hashlib
import itertools
import json
import logging
import os
import re
import stat
import tempfile
from contextlib import suppress
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

from open_webui.tools.visualizations import MAX_HTML_BYTES
from open_webui.utils.rainy_chat_attachments import LOCAL_ENDPOINTS, MACHINE_ID

log = logging.getLogger(__name__)

MAX_BYTES = MAX_HTML_BYTES
MAX_STAGE_ENTRIES = 64
MAX_CAPTURES = 8
MAX_CARDS = 16
HTML_NAME = re.compile(r'[a-z0-9][a-z0-9-]{0,127}\.html', re.ASCII)
ARTIFACT_ID = re.compile(r'[0-9a-f]{32}', re.ASCII)
REF_START = '\ue200visualize\ue202'
REFERENCE = re.compile(r' {0,3}' + REF_START + r'([^\r\n\ue201]{0,4096})\ue201[ \t]*\r?')
QUOTE_PREFIX = re.compile(r'^[ \t]*(?:>[ \t]*)*')
FENCE = re.compile(r'([-+*][ \t]+|[0-9]{1,9}[.)][ \t]+)?(`{3,}|~{3,})([^\r\n]*)\r?$')
SAFE_DIRECTORY_OPERATIONS = hasattr(os, 'O_DIRECTORY') and hasattr(os, 'O_NOFOLLOW') and os.scandir in os.supports_fd
DIRECTORY_FLAGS = os.O_RDONLY | getattr(os, 'O_DIRECTORY', 0) | getattr(os, 'O_NOFOLLOW', 0)
READ_FLAGS = os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0)


def _data_path(name):
    from open_webui.env import DATA_DIR

    return Path(DATA_DIR) / name


def _open_private_directory(path, *, create=False):
    if create:
        path.mkdir(mode=0o700, exist_ok=True)
    fd = os.open(path, DIRECTORY_FLAGS)
    info = os.fstat(fd)
    if info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) & 0o077:
        os.close(fd)
        raise PermissionError('The visualization directory is not private')
    return fd


def _read_file(directory_fd, name):
    with os.fdopen(os.open(name, READ_FLAGS, dir_fd=directory_fd), 'rb') as stream:
        opened = os.fstat(stream.fileno())
        if not stat.S_ISREG(opened.st_mode) or opened.st_nlink != 1 or not 0 < opened.st_size <= MAX_BYTES:
            return None
        data = stream.read(MAX_BYTES + 1)
        finished = os.fstat(stream.fileno())
        if (
            len(data) != opened.st_size
            or finished.st_nlink != 1
            or opened.st_mtime_ns != finished.st_mtime_ns
            or opened.st_ctime_ns != finished.st_ctime_ns
        ):
            return None
        data.decode('utf-8')
        return data


def _storage_name(chat_id, message_id, artifact_id):
    return hashlib.sha256(json.dumps([chat_id, message_id, artifact_id]).encode()).hexdigest()


def _save_visualization(chat_id, message_id, artifact_id, data):
    directory_fd = _open_private_directory(_data_path('codex-visualizations'), create=True)
    name = _storage_name(chat_id, message_id, artifact_id)
    try:
        file_fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o400, dir_fd=directory_fd)
        try:
            with os.fdopen(file_fd, 'wb') as stream:
                stream.write(data)
        except OSError:
            with suppress(OSError):
                os.unlink(name, dir_fd=directory_fd)
            raise
    finally:
        os.close(directory_fd)


def read_visualization(chat_id, message_id, artifact_id):
    """Read a stored snapshot at its original chat and message binding."""
    if not SAFE_DIRECTORY_OPERATIONS or not isinstance(artifact_id, str) or not ARTIFACT_ID.fullmatch(artifact_id):
        return None
    try:
        directory_fd = _open_private_directory(_data_path('codex-visualizations'))
        try:
            return _read_file(directory_fd, _storage_name(chat_id, message_id, artifact_id))
        finally:
            os.close(directory_fd)
    except (OSError, UnicodeError):
        return None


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
        try:
            root = _data_path('codex-visualization-staging')
            os.close(_open_private_directory(root, create=True))
            temporary = tempfile.TemporaryDirectory(prefix='turn-', dir=root)
            return cls(temporary, _open_private_directory(temporary.name))
        except OSError:
            if temporary is not None:
                with suppress(OSError):
                    temporary.cleanup()
            log.warning('Could not allocate Codex visualization staging', exc_info=True)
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
        data = _read_file(self.fd, name)
        if data is None:
            return False
        _save_visualization(chat_id, message_id, artifact_id, data)
        self.captures += 1
        return True

    def close(self):
        os.close(self.fd)
        self.temporary.cleanup()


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
