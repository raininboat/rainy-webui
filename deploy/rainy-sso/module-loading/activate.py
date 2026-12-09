#!/usr/bin/env python3
"""Atomically switch the installed, user-owned WebUI frontend to the verified module graph."""

import hashlib
import os
from pathlib import Path
import shutil
import sys
import tempfile

if len(sys.argv) != 5 or sys.argv[1] not in ('apply', 'rollback'):
    raise SystemExit('Usage: activate.py apply|rollback FRONTEND GENERATED_DIR BACKUP_DIR')
action, frontend, generated, backup = sys.argv[1], *map(Path, sys.argv[2:])
if any(not d.is_absolute() for d in (frontend, generated, backup)):
    raise SystemExit('absolute paths required')
if frontend.stat().st_uid != os.getuid() or generated.stat().st_uid != os.getuid():
    raise SystemExit('unexpected frontend or staging owner')
index = frontend / 'index.html'
before = (generated / 'source.sha256').read_text().strip()
candidate = (generated / 'index.html').read_bytes()
after = hashlib.sha256(candidate).hexdigest()
saved = backup / ('index-' + before + '.html')
(version,) = list(generated.glob('immutable-*'))
active = hashlib.sha256(index.read_bytes()).hexdigest()
if active != (before if action == 'apply' else after):
    if active == (after if action == 'apply' else before):
        print('Already ' + action)
        sys.exit()
    raise SystemExit('The installed index changed; refused to overwrite it')
if action == 'apply':
    backup.mkdir(parents=True, exist_ok=True, mode=0o700)
    if not saved.exists():
        saved.write_bytes(index.read_bytes())
    if hashlib.sha256(saved.read_bytes()).hexdigest() != before:
        raise SystemExit('Invalid saved original')
    target = frontend / '_app' / version.name
    if not target.exists():
        with tempfile.TemporaryDirectory(dir=target.parent, prefix='.module-build-') as staging:
            tree = Path(staging) / 'tree'
            shutil.copytree(version, tree, symlinks=True)
            for f in tree.rglob('*'):
                if f.is_symlink() and not str(os.readlink(f)).startswith(('../immutable/', '../../immutable/')):
                    raise SystemExit('Unexpected resource link')
            os.rename(tree, target)
    if (target / 'preload.js').read_bytes() != (version / 'preload.js').read_bytes():
        raise SystemExit('Installed module version conflicts with the candidate')
    # Keep the two small manifests and the patched helper needed for rollback, even after QA cleanup.
    release = backup / version.name
    release.mkdir(exist_ok=True)
    (release / version.name).mkdir(exist_ok=True)
    (release / 'source.sha256').write_text(before)
    (release / 'index.html').write_bytes(candidate)
    data = candidate
else:
    data = saved.read_bytes()
    if hashlib.sha256(data).hexdigest() != before:
        raise SystemExit('Invalid saved original')
with tempfile.NamedTemporaryFile(dir=frontend, prefix='.chat-index-', delete=False) as out:
    out.write(data)
    out.flush()
    os.fsync(out.fileno())
    os.fchmod(out.fileno(), index.stat().st_mode & 0o777)
os.replace(out.name, index)
print(action, version.name, hashlib.sha256(index.read_bytes()).hexdigest())
