"""Store and expire Open WebUI chat attachments outside the project workspace."""

import argparse
from contextlib import contextmanager
from dataclasses import dataclass
import fcntl
import json
import math
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
from tempfile import TemporaryDirectory
import time
from typing import BinaryIO
import unicodedata
from uuid import uuid4


ROOT = Path.home() / '.local/state/research-webui/chat-attachments'
MACHINE_ID = 'rainy-workspace'
LOCAL_ENDPOINTS = {'http://127.0.0.1:17861', 'http://localhost:17861', 'http://[::1]:17861'}
EXCHANGE_TOOL = '/usr/local/lib/rainy-sso/rainy-exchange'
TTL_SECONDS = 24 * 60 * 60
CHUNK_SIZE = 1024 * 1024
MANIFEST_LIMIT = 64 * 1024
MANIFEST = 'attachment.json'
PAYLOAD_DIR = 'file'
UPLOAD_PREFIX = '.upload-'
EXPIRED_PREFIX = '.expired-'
IDENTIFIER = re.compile(r'[0-9a-f]{32}\Z')
DIRECTORY_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
READ_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
WRITE_FLAGS = os.O_WRONLY | os.O_CREAT | os.O_EXCL


class NotFound(LookupError):
    pass


class Expired(NotFound):
    pass


class TooLarge(ValueError):
    pass


class InboxUnavailable(RuntimeError):
    pass


class InvalidName(ValueError):
    pass


@dataclass(frozen=True)
class Attachment:
    id: str
    path: Path
    name: str
    size: int
    expires_at: float
    owner: str
    machine: str

    def as_dict(self) -> dict:
        return {
            'id': self.id,
            'path': str(self.path),
            'name': self.name,
            'size': self.size,
            'expires_at': self.expires_at,
        }


def _safe_name(name: str) -> str:
    name = name.replace('\\', '/').rsplit('/', 1)[-1].strip()
    name = ''.join('_' if unicodedata.category(char).startswith('C') else char for char in name)
    if name in {'', '.', '..'} or len(os.fsencode(name)) > 255:
        raise InvalidName('Invalid attachment filename')
    return name


@contextmanager
def _directory(path, *, parent=None):
    fd = os.open(path, DIRECTORY_FLAGS, dir_fd=parent)
    try:
        yield fd
    finally:
        os.close(fd)


def _read_regular(name: str, *, parent: int) -> BinaryIO:
    fd = os.open(name, READ_FLAGS, dir_fd=parent)
    try:
        mode = os.fstat(fd).st_mode
        if not stat.S_ISREG(mode):
            raise NotFound('Attachment file is unavailable')
        return os.fdopen(fd, 'rb')
    except BaseException:
        os.close(fd)
        raise


def _write_new(name: str, *, parent: int) -> BinaryIO:
    fd = os.open(name, WRITE_FLAGS, mode=0o600, dir_fd=parent)
    return os.fdopen(fd, 'wb')


def _flush(file: BinaryIO) -> None:
    file.flush()
    os.fsync(file.fileno())


def _inbox_name(name: str) -> str:
    # Exchange skips hidden files and reserves space for same-name suffixes.
    if name.startswith('.'):
        name = '_' + name
    limit = 240
    if len(name.encode()) <= limit:
        return name
    stem, extension = os.path.splitext(name)
    extension = extension.encode()[:64].decode(errors='ignore').rstrip()
    stem = stem.encode()[: limit - len(extension.encode())].decode(errors='ignore').rstrip()
    return stem + extension


class Store:
    def __init__(self, root: Path = ROOT, clock=time.time):
        self.root = Path(os.path.abspath(root))
        self._clock = clock

    @contextmanager
    def _root_directory(self):
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        with _directory(self.root) as root_fd:
            info = os.fstat(root_fd)
            if info.st_uid != os.geteuid() or info.st_mode & 0o077:
                raise PermissionError('The chat attachment directory must be private')
            yield root_fd

    def _path(self, attachment_id: str, name: str) -> Path:
        return self.root / attachment_id / PAYLOAD_DIR / name

    def put(self, source: BinaryIO, name: str, owner: str, machine: str, max_bytes: int | None = None) -> Attachment:
        name = _safe_name(name)
        attachment_id = uuid4().hex
        staging = UPLOAD_PREFIX + attachment_id
        size = 0
        with self._root_directory() as root_fd:
            os.mkdir(staging, mode=0o700, dir_fd=root_fd)
            try:
                with _directory(staging, parent=root_fd) as staging_fd:
                    fcntl.flock(staging_fd, fcntl.LOCK_EX)
                    os.mkdir(PAYLOAD_DIR, mode=0o700, dir_fd=staging_fd)
                    with _directory(PAYLOAD_DIR, parent=staging_fd) as payload_fd:
                        with _write_new(name, parent=payload_fd) as output:
                            while chunk := source.read(CHUNK_SIZE):
                                size += len(chunk)
                                if max_bytes is not None and size > max_bytes:
                                    raise TooLarge('Attachment exceeds the upload limit')
                                output.write(chunk)
                            os.fchmod(output.fileno(), 0o400)
                            _flush(output)
                        os.fsync(payload_fd)
                    record = Attachment(
                        attachment_id,
                        self._path(attachment_id, name),
                        name,
                        size,
                        self._clock() + TTL_SECONDS,
                        owner,
                        machine,
                    )
                    manifest = {
                        'name': name,
                        'size': size,
                        'expires_at': record.expires_at,
                        'owner': owner,
                        'machine': machine,
                    }
                    with _write_new(MANIFEST, parent=staging_fd) as output:
                        output.write(json.dumps(manifest).encode())
                        _flush(output)
                    os.fsync(staging_fd)
                    os.rename(staging, attachment_id, src_dir_fd=root_fd, dst_dir_fd=root_fd)
                    os.fsync(root_fd)
            finally:
                shutil.rmtree(staging, dir_fd=root_fd, ignore_errors=True)
        return record

    def _record(self, attachment_id: str, directory_fd: int) -> Attachment:
        try:
            with _read_regular(MANIFEST, parent=directory_fd) as source:
                data = json.loads(source.read(MANIFEST_LIMIT))
            name = data['name']
            size = data['size']
            expires_at = data['expires_at']
            owner = data['owner']
            machine = data['machine']
            if (
                not isinstance(name, str)
                or name != _safe_name(name)
                or type(size) is not int
                or size < 0
                or type(expires_at) not in {float, int}
                or not math.isfinite(expires_at)
                or not isinstance(owner, str)
                or not isinstance(machine, str)
            ):
                raise ValueError('Invalid attachment metadata')
        except (OSError, ValueError, TypeError, KeyError, OverflowError) as exc:
            raise NotFound('Attachment is unavailable') from exc
        return Attachment(attachment_id, self._path(attachment_id, name), name, size, expires_at, owner, machine)

    def _check_expiration(self, record: Attachment) -> None:
        if self._clock() >= record.expires_at:
            raise Expired('Attachment has expired')

    @contextmanager
    def _access(self, attachment_id: str, owner: str, machine: str):
        if not isinstance(attachment_id, str) or not IDENTIFIER.fullmatch(attachment_id):
            raise NotFound('Attachment is unavailable')
        with self._root_directory() as root_fd:
            try:
                with _directory(attachment_id, parent=root_fd) as attachment_fd:
                    record = self._record(attachment_id, attachment_fd)
                    if record.owner != owner or record.machine != machine:
                        raise NotFound('Attachment is unavailable')
                    self._check_expiration(record)
                    yield record, attachment_fd
            except OSError as exc:
                raise NotFound('Attachment is unavailable') from exc

    def get(self, attachment_id: str, owner: str, machine: str) -> Attachment:
        record, source = self.open_for_read(attachment_id, owner, machine)
        source.close()
        return record

    def contains(self, path: Path | str) -> bool:
        candidate = Path(path)
        if not candidate.is_absolute():
            return False
        if Path(os.path.abspath(candidate)).is_relative_to(self.root):
            return True
        try:
            return candidate.resolve().is_relative_to(self.root)
        except (OSError, RuntimeError, ValueError):
            return False

    def get_path(self, path: Path | str, owner: str, machine: str) -> Attachment | None:
        candidate = Path(path)
        if not self.contains(candidate):
            return None
        if not candidate.is_relative_to(self.root):
            raise NotFound('Use the original attachment reference')
        relative = candidate.relative_to(self.root)
        if len(relative.parts) != 3 or relative.parts[1] != PAYLOAD_DIR:
            raise NotFound('Attachment is unavailable')
        record = self.get(relative.parts[0], owner, machine)
        if record.path != candidate:
            raise NotFound('Use the original attachment reference')
        return record

    def open_for_read(self, attachment_id: str, owner: str, machine: str) -> tuple[Attachment, BinaryIO]:
        with self._access(attachment_id, owner, machine) as (record, attachment_fd):
            with _directory(PAYLOAD_DIR, parent=attachment_fd) as payload_fd:
                source = _read_regular(record.name, parent=payload_fd)
            try:
                self._check_expiration(record)
                if os.fstat(source.fileno()).st_size != record.size:
                    raise NotFound('Attachment file is unavailable')
            except BaseException:
                source.close()
                raise
        return record, source

    def save_to_inbox(self, attachment_id: str, owner: str, machine: str, exchange_dir: Path) -> Path:
        record, source = self.open_for_read(attachment_id, owner, machine)
        name = _inbox_name(record.name)
        with source:
            try:
                # Link the already-authorized file under its intake name. Keeping the link in the
                # attachment's own directory also scopes interrupted saves to the existing reaper.
                with TemporaryDirectory(prefix='.inbox-', dir=record.path.parent.parent) as staging:
                    with _directory(staging) as staging_fd:
                        os.link(f'/proc/self/fd/{source.fileno()}', name, dst_dir_fd=staging_fd)
                        self._check_expiration(record)
                        result = subprocess.run(
                            [
                                EXCHANGE_TOOL,
                                '-exchange-dir',
                                str(exchange_dir),
                                'put',
                                'inbox',
                                f'/proc/self/fd/{staging_fd}/{name}',
                            ],
                            pass_fds=(staging_fd,),
                            capture_output=True,
                            text=True,
                            check=True,
                        )
            except (OSError, subprocess.SubprocessError) as exc:
                self._check_expiration(record)
                raise InboxUnavailable('Exchange intake failed') from exc
        destination = Path(result.stdout.removesuffix('\n'))
        if destination.parent.parent != exchange_dir / 'inbox':
            raise InboxUnavailable('Exchange returned an unexpected destination')
        return destination

    def cleanup(self) -> int:
        removed = 0
        now = self._clock()
        with self._root_directory() as root_fd:
            for name in os.listdir(root_fd):
                partial = name.startswith(UPLOAD_PREFIX)
                pending_removal = name.startswith(EXPIRED_PREFIX)
                attachment_id = name.removeprefix(UPLOAD_PREFIX) if partial else name.removeprefix(EXPIRED_PREFIX)
                if not IDENTIFIER.fullmatch(attachment_id):
                    continue
                try:
                    with _directory(name, parent=root_fd) as attachment_fd:
                        if partial:
                            fcntl.flock(attachment_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                            expires_at = os.fstat(attachment_fd).st_mtime + TTL_SECONDS
                        elif not pending_removal:
                            expires_at = self._record(attachment_id, attachment_fd).expires_at
                        if pending_removal or now >= expires_at:
                            expired = EXPIRED_PREFIX + attachment_id
                            if not pending_removal:
                                os.rename(name, expired, src_dir_fd=root_fd, dst_dir_fd=root_fd)
                            shutil.rmtree(expired, dir_fd=root_fd)
                            removed += 1
                except (FileNotFoundError, BlockingIOError, NotADirectoryError, NotFound):
                    continue
            if removed:
                os.fsync(root_fd)
        return removed


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['cleanup'])
    parser.add_argument('root', nargs='?', type=Path, default=ROOT)
    args = parser.parse_args()
    removed = Store(args.root).cleanup()
    if removed:
        print(f'Removed {removed} expired chat attachments')


if __name__ == '__main__':
    main()
