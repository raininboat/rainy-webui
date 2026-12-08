#!/usr/bin/env python3
"""Prepare a versioned, reversible WebUI client without editing the wheel's original modules."""

import argparse
import hashlib
import json
from pathlib import Path
import posixpath
import re
import shutil
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
SOURCE = re.compile(r"""(?:\bfrom\s*|\bimport\s*)["'](\.{1,2}/[^"'\s]+\.js)["']""")
HINT = re.compile(r'<link href="(/_app/immutable/[^"]+)" rel="(modulepreload|stylesheet)"\s*/?>')
VERSIONED_PATH = re.compile(r'/_app/(immutable-[0-9a-f]{12})/')
BOOT = re.compile(
    r'Promise\.all\(\[\s*import\("([^"]+)"\),\s*import\("([^"]+)"\)\s*\]\)'
    r'\.then\(\(\[kit, app\]\) => \{\s*kit\.start\(app, element\);\s*\}\);'
)
PRELOADER_SCRIPT = re.compile(
    r'<script (?:src="/_app/immutable-[0-9a-f]{12}/preload\.js"|id="rainy-preloader")>.*?</script>',
    re.DOTALL,
)


def render_loader(root):
    graph = {}
    for f in sorted(root.glob('*/*.js')):
        name = f.relative_to(root).as_posix()
        deps = sorted(
            {posixpath.normpath(posixpath.join(posixpath.dirname(name), s)) for s in SOURCE.findall(f.read_text())}
        )
        graph[name] = deps
    seen, active = set(), set()

    def visit(name):
        if name in active:
            raise ValueError('Module cycle unsupported: ' + name)
        if name not in seen:
            active.add(name)
            for dep in graph[name]:
                visit(dep)
            active.remove(name)
            seen.add(name)

    for name in graph:
        visit(name)
    auth_nodes = []
    for source_map in (root / 'nodes').glob('*.js.map'):
        sources = json.loads(source_map.read_text())['sources']
        if any(source.endswith('/src/routes/auth/+page.svelte') for source in sources):
            auth_nodes.append('nodes/' + source_map.stem)
    if len(auth_nodes) != 1 or auth_nodes[0] not in graph:
        raise ValueError('Expected one Open WebUI auth page module')
    return (
        (HERE / 'preload.js')
        .read_text()
        .replace('__STATIC_DEPENDENCIES__', json.dumps(graph, separators=(',', ':')))
        .replace('__AUTH_MODULE__', auth_nodes[0])
        .replace('__BUILD_VERSION__', json.dumps(json.loads((root.parent / 'version.json').read_text())['version']))
    )


def inline_loader(loader):
    if re.search(r'</script', loader, re.IGNORECASE):
        raise ValueError('Unexpected script terminator in the Open WebUI preloader')
    return f'<script id="rainy-preloader">\n{loader}</script>'


def prepare(frontend, out):
    root = frontend / '_app/immutable'
    original = (frontend / 'index.html').read_text()
    hints = HINT.findall(original)
    if not hints or 'const element = document.currentScript.parentElement;' not in original:
        raise ValueError('Unrecognized Open WebUI index')
    helpers = [
        f
        for f in (root / 'chunks').glob('*.js')
        if 'vite:preloadError' in f.read_text() and 'getElementsByTagName("link")' in f.read_text()
    ]
    if len(helpers) != 1 or 'export{w as _}' not in helpers[0].read_text():
        raise ValueError('Unexpected Vite preload helper')
    loader = render_loader(root)
    helper = """export function _(run, files, base) {
  return window.rainyImport(run, files || [], base).catch(error => {
    const event = new Event("vite:preloadError", { cancelable: true });
    event.payload = error;
    if (window.dispatchEvent(event)) throw error;
  });
}
"""
    tag = hashlib.sha256((original + loader + helper).encode()).hexdigest()[:12]
    alias = 'immutable-' + tag
    tree = out / alias
    tree.mkdir(parents=True)
    # Preserve relative module / asset URLs. Directory symlinks stay inside the original frontend root.
    for child in root.iterdir():
        if child.is_dir() and child.name != 'chunks':
            (tree / child.name).symlink_to('../immutable/' + child.name, target_is_directory=True)
        elif child.name == 'chunks':
            (tree / 'chunks').mkdir()
            for f in child.iterdir():
                if f.name != helpers[0].name:
                    (tree / 'chunks' / f.name).symlink_to('../../immutable/chunks/' + f.name)
                else:
                    (tree / 'chunks' / f.name).write_text(helper)
        else:
            (tree / child.name).symlink_to('../immutable/' + child.name)
    loader = loader.replace('__RELEASE__', tag)
    (tree / 'preload.js').write_text(loader)
    boot = HINT.sub('', original).replace('/_app/immutable/', '/_app/' + alias + '/')
    entries = BOOT.findall(boot)
    if len(entries) != 1 or any(not path.startswith(f'/_app/{alias}/entry/') for path in entries[0]):
        raise ValueError('Unexpected Svelte boot script')
    paths = [s.replace('/_app/immutable/', '/_app/' + alias + '/') for s, _ in hints]
    boot_args = ','.join(json.dumps(arg, separators=(',', ':')) for arg in (paths, entries[0]))
    boot = BOOT.sub(lambda _: f'window.rainyStart({boot_args}, ([kit, app]) => kit.start(app, element));', boot)
    boot = boot.replace('data-sveltekit-preload-data="hover"', 'data-sveltekit-preload-code="hover"')
    boot = boot.replace('</head>', inline_loader(loader) + '\n</head>')
    (out / 'index.html').write_text(boot)
    (out / 'source.sha256').write_text(hashlib.sha256(original.encode()).hexdigest())
    print(alias, len(hints), 'initial hints')


def update_loader(frontend, out):
    original = (frontend / 'index.html').read_bytes().decode()
    namespaces = set(VERSIONED_PATH.findall(original))
    if len(namespaces) != 1 or 'window.rainyStart(' not in original:
        raise ValueError('Expected an active versioned Open WebUI index')
    active = namespaces.pop()
    root = frontend / '_app' / active
    current = (root / 'preload.js').read_text()
    loader = render_loader(root)
    if (
        current == loader.replace('__RELEASE__', active.removeprefix('immutable-'))
        and inline_loader(current) in original
    ):
        raise ValueError('The installed preloader is already current')
    tag = hashlib.sha256((original + loader).encode()).hexdigest()[:12]
    alias = 'immutable-' + tag
    candidate = original.replace(f'/_app/{active}/', f'/_app/{alias}/')
    loader = loader.replace('__RELEASE__', tag)
    candidate, replacements = PRELOADER_SCRIPT.subn(lambda _: inline_loader(loader), candidate)
    if replacements != 1:
        raise ValueError('Expected one preloader script in the active index')

    if out.exists():
        raise FileExistsError(out)
    with TemporaryDirectory(dir=out.parent, prefix='.preload-update-') as temporary:
        staged = Path(temporary) / 'release'
        staged.mkdir()
        tree = staged / alias
        shutil.copytree(root, tree, symlinks=True)
        preloader = tree / 'preload.js'
        preloader.unlink()
        preloader.write_text(loader)
        (staged / 'index.html').write_text(candidate)
        (staged / 'source.sha256').write_text(hashlib.sha256(original.encode()).hexdigest())
        staged.rename(out)
    print(alias)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--update-loader', action='store_true')
    parser.add_argument('frontend', type=Path)
    parser.add_argument('out', type=Path)
    args = parser.parse_args()
    if args.update_loader:
        update_loader(args.frontend, args.out)
    else:
        prepare(args.frontend, args.out)
