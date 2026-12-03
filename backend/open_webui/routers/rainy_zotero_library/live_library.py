"""Read the personal Zotero library through zotero-cli's WAL-aware reader."""

from collections import Counter, defaultdict
from functools import lru_cache
from hashlib import sha256
from html import unescape
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import unicodedata
from zipfile import ZipFile

from zotero_mcp.local_db import LocalZoteroReader

HERE = Path(__file__).resolve().parent
ROOT = 'library'
UNFILED = 'unfiled'


class NoteText(HTMLParser):
    breaks = {'p', 'br', 'div', 'li', 'tr', 'td', 'blockquote', 'pre', *(f'h{i}' for i in range(1, 7))}
    hidden = {'script', 'style', 'template', 'iframe', 'object', 'svg', 'math'}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.depth = 0

    def handle_starttag(self, tag, attrs):
        if tag in self.hidden:
            self.depth += 1
        if tag in self.breaks and not self.depth:
            self.parts.append('\n')

    def handle_endtag(self, tag):
        if tag in self.hidden:
            self.depth = max(0, self.depth - 1)
        if tag in self.breaks and not self.depth:
            self.parts.append('\n')

    def handle_data(self, data):
        if not self.depth:
            self.parts.append(data)


def note_text(value):
    parser = NoteText()
    parser.feed(value or '')
    parser.close()
    return '\n'.join(s.strip() for s in ''.join(parser.parts).splitlines() if s.strip())


def revision(db):
    parts = []
    for path in (db, Path(str(db) + '-wal')):
        try:
            s = path.stat()
            parts.append((s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns))
        except FileNotFoundError:
            parts.append(None)
    if parts[0] is None:
        raise FileNotFoundError(db)
    return sha256(repr(parts).encode()).hexdigest()


@lru_cache(maxsize=1)
def schema():
    candidates = sorted(
        Path('/opt/rainy-desktop').glob('Zotero*/app/omni.ja'), key=lambda p: p.stat().st_mtime_ns, reverse=True
    )
    for path in candidates:
        with ZipFile(path) as archive:
            data = json.loads(archive.read('resource/schema/global/schema.json'))
        labels = data['locales']['zh-CN']
        labels['fields'].update(dateAdded='添加时间', dateModified='修改时间')
        return labels, {kind['itemType']: [f['field'] for f in kind['fields']] for kind in data['itemTypes']}
    return {'itemTypes': {}, 'fields': {}, 'creatorTypes': {}}, {}


SCIENTIFIC_MARKUP = re.compile(r'</?(?:i|b|em|strong|sub|sup|span|sc|smallcaps)\b[^>]*>', re.I)
YEAR = re.compile(r'\b(?:1[5-9]|20)\d{2}\b')
PAGE_SIZE = 20


def normalized(text):
    return unicodedata.normalize('NFKC', unescape(SCIENTIFIC_MARKUP.sub('', text))).casefold()


class Library:
    def __init__(self):
        self.reader = LocalZoteroReader()
        self.path = Path(self.reader.db_path).resolve()
        self.version = None

    def refresh(self):
        current = revision(self.path)
        if self.version == current:
            return
        for _ in range(3):
            self.reader.close()
            conn = self.reader._get_connection()
            wal = Path(str(self.path) + '-wal')
            try:
                has_frames = wal.stat().st_size > 32
            except FileNotFoundError:
                has_frames = False
            if has_frames and self.reader._connection_target[0] != 'snapshot':
                self.reader.close()
                raise RuntimeError('WAL snapshot unavailable')
            conn.execute('PRAGMA query_only=ON')
            conn.execute('BEGIN')
            try:
                self.read_catalog(conn)
            finally:
                conn.rollback()
            after = revision(self.path)
            if after == current:
                self.version = current
                return
            current = after
        raise RuntimeError('library_changed')

    def read_catalog(self, conn):
        (library_id,) = conn.execute("SELECT libraryID FROM libraries WHERE type='user'").fetchone()
        folders = {ROOT: {'key': ROOT, 'name': '我的文库', 'parentCollection': None}}
        for record in self.reader.list_collections():
            c = record['data']
            folders[c['key']] = {'key': c['key'], 'name': c['name'], 'parentCollection': c['parentCollection'] or ROOT}
        folders[UNFILED] = {'key': UNFILED, 'name': '未归入集合', 'parentCollection': ROOT}
        for c in folders.values():
            if c['parentCollection'] and c['parentCollection'] not in folders:
                c['parentCollection'] = ROOT
        # Read every live top-level item, including standalone notes and attachments.
        rows = conn.execute(
            """
            SELECT i.itemID,i.key,t.typeName,i.dateAdded,n.title AS noteTitle FROM items i
            JOIN itemTypesCombined t USING(itemTypeID)
            LEFT JOIN itemNotes n USING(itemID) LEFT JOIN itemAttachments a USING(itemID)
            LEFT JOIN itemAnnotations ann USING(itemID) LEFT JOIN deletedItems d USING(itemID)
            WHERE i.libraryID=? AND d.itemID IS NULL AND ann.itemID IS NULL
              AND n.parentItemID IS NULL AND a.parentItemID IS NULL ORDER BY i.dateAdded DESC,i.key
        """,
            (library_id,),
        )
        by_id = {}
        for row in rows:
            by_id[row['itemID']] = {
                'key': row['key'],
                'itemType': row['typeName'],
                'title': row['noteTitle'] or '',
                'dateAdded': row['dateAdded'],
                'fields': {},
                'creators': [],
                'tags': [],
                'collections': [],
            }
        # Only list/search fields are read in bulk. Abstracts, notes and attachments are hydrated by key.
        fields = (
            'title',
            'caseName',
            'nameOfAct',
            'subject',
            'date',
            'DOI',
            'publicationTitle',
            'proceedingsTitle',
            'university',
        )
        for row in conn.execute(
            """SELECT d.itemID,f.fieldName,v.value FROM fieldsCombined f JOIN itemData d USING(fieldID)
                             JOIN itemDataValues v USING(valueID) WHERE f.fieldName IN ("""
            + ','.join('?' * len(fields))
            + ')',
            fields,
        ):
            if item := by_id.get(row[0]):
                name, value = row[1], row[2]
                if name in ('title', 'caseName', 'nameOfAct', 'subject'):
                    if not item['title'] or name == 'title':
                        item['title'] = value
                else:
                    item['fields'][name] = re.sub(r'^\d{4}-\d{2}-\d{2} (?=.)', '', value) if name == 'date' else value
        for i, first, last, single in conn.execute("""SELECT ic.itemID,c.firstName,c.lastName,c.fieldMode
                     FROM itemCreators ic JOIN creators c USING(creatorID) ORDER BY ic.itemID,ic.orderIndex"""):
            if i in by_id:
                by_id[i]['creators'].append({'name': last} if single else {'firstName': first, 'lastName': last})
        for i, name in conn.execute(
            'SELECT it.itemID,t.name FROM itemTags it JOIN tags t USING(tagID) ORDER BY t.name'
        ):
            if i in by_id:
                by_id[i]['tags'].append(name)
        for i, key in conn.execute(
            'SELECT ci.itemID,c.key FROM collectionItems ci JOIN collections c USING(collectionID)'
        ):
            if i in by_id and key in folders:
                by_id[i]['collections'].append(key)
        items = {p['key']: p for p in by_id.values()}
        members = defaultdict(set)
        for key, item in items.items():
            for c in item['collections'] or [UNFILED]:
                members[c].add(key)
        self.direct = {k: set(members[k]) for k in folders}
        children = defaultdict(list)
        for c in folders.values():
            children[c['parentCollection']].append(c['key'])

        def gather(key):
            for child in children[key]:
                members[key].update(gather(child))
            return members[key]

        gather(ROOT)
        labels, order = schema()
        self.library_id, self.items, self.members = library_id, items, members
        self.search_text = {}
        for key, item in items.items():
            authors = [' '.join(c.values()) for c in item['creators']]
            f = item['fields']
            self.search_text[key] = normalized(
                ' '.join([key, item['title'], *authors, f.get('date', ''), f.get('DOI', '')])
            )
        titles = {k: normalized(p['title']) for k, p in items.items()}
        by_title = sorted(items, key=lambda k: (titles[k], k))

        def item_year(k):
            match = YEAR.search(items[k]['fields'].get('date', ''))
            return int(match[0]) if match else 0

        self.order = {'added': list(items), 'title': by_title, 'year': sorted(by_title, key=item_year, reverse=True)}
        self.catalog = {
            'live': True,
            'rootKey': ROOT,
            'unfiledKey': UNFILED,
            'collections': list(folders.values()),
            'items': [],
            'labels': labels,
            'fieldOrder': order,
            'firstPage': self.list_page(ROOT, True, '', [], 'added', 0),
        }

    def matches(self, members, query):
        words = normalized(query).split()
        return {k for k in members if all(word in self.search_text[k] for word in words)} if words else members

    def list_page(self, collection, recursive, query, tags, sort, page):
        members = (self.members if recursive or query.strip() or tags or collection == ROOT else self.direct)[
            collection
        ]
        matching = self.matches(members, query)
        if tags:
            wanted = set(tags)
            matching = {k for k in matching if wanted.issubset(self.items[k]['tags'])}
        total = len(matching)
        page = min(page, max(0, (total - 1) // PAGE_SIZE))
        ordered = [k for k in self.order[sort] if k in matching]
        entries = []
        for key in ordered[page * PAGE_SIZE : (page + 1) * PAGE_SIZE]:
            item = self.items[key]
            entries.append(
                {
                    'key': key,
                    'title': item['title'],
                    'itemType': item['itemType'],
                    'fields': item['fields'],
                    'creators': item['creators'][:1],
                    'creatorCount': len(item['creators']),
                }
            )
        return {'total': total, 'page': page, 'items': entries}

    def tag_page(self, collection, query, text, page):
        counts = Counter(tag for k in self.matches(self.members[collection], query) for tag in self.items[k]['tags'])
        text = normalized(text)
        tags = sorted((t for t in counts if text in normalized(t)), key=lambda t: (-counts[t], normalized(t), t))
        return {'total': len(tags), 'tags': [[t, counts[t]] for t in tags[page * 60 : (page + 1) * 60]]}

    def children(self, keys):
        return self.reader.get_children_of(keys, library_id=self.library_id)

    def attachment(self, d, children):
        filename = d.get('filename', '')
        stored = d['linkMode'] in {'imported_file', 'imported_url'} and bool(filename)
        present = (
            stored
            and Path(filename).name == filename
            and (self.path.parent / 'storage' / d['key'] / filename).is_file()
        )
        notes = []
        for item in children:
            a = item['data']
            if a['itemType'] == 'annotation':
                notes.append(
                    {
                        'text': a.get('annotationText'),
                        'comment': a.get('annotationComment'),
                        'page': a.get('annotationPageLabel'),
                        'type': a.get('annotationType'),
                    }
                )
        return {
            'key': d['key'],
            'title': d.get('title') or filename,
            'filename': filename,
            'stored': stored,
            'localAvailable': bool(present),
            'contentType': d['contentType'],
            'annotationCount': len(notes),
            'annotations': notes,
        }

    def detail(self, key):
        if key not in self.items:
            raise KeyError(key)
        d = self.reader.get_full_items([key], library_id=self.library_id, include_trashed=False)[key]['data']
        children = [x['data'] for x in self.children([key])[key]]
        files = [x for x in children if x['itemType'] == 'attachment']
        if d['itemType'] == 'attachment':
            files = [d]
        grandchildren = self.children([x['key'] for x in files])
        internal = {
            'key',
            'version',
            'itemType',
            'title',
            'creators',
            'tags',
            'collections',
            'relations',
            'dateAdded',
            'dateModified',
            'note',
            'parentItem',
            'deleted',
        }
        notes = [
            {'key': n['key'], 'title': note_text(n.get('title')), 'text': note_text(n['note'])}
            for n in children
            if n['itemType'] == 'note'
        ]
        relations = []
        for predicate, values in d['relations'].items():
            for uri in values if isinstance(values, list) else [values]:
                related = uri.rstrip('/').split('/')[-1]
                if related in self.items:
                    relations.append({'key': related, 'title': self.items[related]['title'], 'predicate': predicate})
        return {
            **self.items[key],
            'creators': d.get('creators', []),
            'fields': {k: v for k, v in d.items() if k not in internal},
            'abstractNote': d.get('abstractNote', ''),
            'dateModified': d['dateModified'],
            'noteText': note_text(d.get('note')),
            'notes': notes,
            'relations': relations,
            'attachments': [self.attachment(f, grandchildren[f['key']]) for f in files],
        }


def serve():
    os.umask(0o077)
    # Keep native reader/Chroma snapshots on private disk, away from the shared tmpfs.
    scratch = Path(os.environ.get('XDG_CACHE_HOME', Path.home() / '.cache')) / 'rainy-zotero-webui'
    scratch.mkdir(mode=0o700, parents=True, exist_ok=True)
    tempfile.tempdir = os.environ['TMPDIR'] = str(scratch)
    os.environ['ZOTERO_MCP_DB_SNAPSHOT_MIN_INTERVAL'] = '0'
    sys.path.insert(0, str(HERE))
    lib = Library()
    for line in sys.stdin:
        operation = {}
        try:
            operation = json.loads(line)
            lib.refresh()
            op = operation['op']
            if op == 'library':
                result = {'revision': lib.version}
                if operation.get('known') != lib.version:
                    result['catalog'] = lib.catalog
            elif op == 'list':
                result = lib.list_page(
                    operation['collection'],
                    operation['recursive'],
                    operation['query'],
                    operation['tags'],
                    operation['sort'],
                    operation['page'],
                )
            elif op == 'tags':
                result = lib.tag_page(operation['collection'], operation['query'], operation['text'], operation['page'])
            elif op == 'item':
                result = lib.detail(operation['key'])
            elif op == 'search':
                from live_semantic import search

                result = search(lib, operation['query'], operation['collection'])
            else:
                raise ValueError('invalid_operation')
            reply = {'result': result}
        except Exception as e:
            code = getattr(e, 'code', None)
            if not isinstance(code, str):
                code = (
                    'item_unavailable'
                    if isinstance(e, KeyError)
                    else ('passage_index_unavailable' if operation.get('op') == 'search' else 'panel_unavailable')
                )
            print(f'Zotero reader: {type(e).__name__} ({code})', file=sys.stderr, flush=True)
            reply = {'error': code}
        print(json.dumps(reply, ensure_ascii=False, separators=(',', ':')), flush=True)


if __name__ == '__main__':
    serve()
