"""Read existing full-text vectors on demand. Chroma only opens a private copy."""

import asyncio
from collections import defaultdict
from functools import lru_cache
import json
from pathlib import Path
import shutil
import sqlite3
from tempfile import TemporaryDirectory

import chromadb
from chromadb.config import Settings
import numpy as np
from rainy_zotero_passages import ranked_records, query_embedding, SearchError, validate_query
from site_assets import load_query_config, QUERY_VECTORS

LIVE = Path.home() / '.config/zotero-mcp/chroma_db'
MODEL, EXAMPLES = load_query_config()


def signature(directory):
    return {
        p.relative_to(directory): (p.stat().st_size, p.stat().st_mtime_ns)
        for p in directory.rglob('*')
        if p.is_file() and not p.name.endswith('-shm')
    }


def make_snapshot(target):
    before = signature(LIVE)
    target.mkdir()
    live_db = LIVE / 'chroma.sqlite3'
    with sqlite3.connect(live_db.as_uri() + '?mode=ro', uri=True) as src:
        src.execute('PRAGMA query_only=ON')
        with sqlite3.connect(target / 'chroma.sqlite3') as dst:
            src.backup(dst)
    for directory in LIVE.iterdir():
        if directory.is_dir():
            shutil.copytree(directory, target / directory.name)
    if before != signature(LIVE):
        raise RuntimeError('The live index changed during snapshotting. Retry with a stable source.')
    return before


def catalog_boundary(rows, item):
    # The installed indexer embeds [bibliography + two newlines + source
    # document] in overlapping windows, strip()ing whitespace in each. Verify
    # the entire proposed prefix against every stored window that overlaps it.
    # A currently populated abstract may have been added after indexing.
    first = rows[0]
    for abstract in dict.fromkeys((item.get('abstractNote', ''), '')):
        parts = [first['title'], first['creators'], abstract, first['publication'], first['tags']]
        prefix = ' '.join(part for part in parts if part) + '\n\n'
        proved_boundary = False
        matches = True
        for meta in rows:
            start, end = meta['char_start'], meta['char_end']
            if start >= len(prefix):
                break
            if end <= len(prefix):
                matches = prefix[start:end].strip() == meta['chroma:document']
            else:
                tail = prefix[start:].lstrip(' \t\r')
                matches = meta['chroma:document'].startswith(tail)
                if matches and len(tail) > 2:
                    proved_boundary = True
            if not matches:
                break
        if matches and proved_boundary:
            return len(prefix)
    raise ValueError(f'Cannot verify the end of catalogue text for {item["key"]}')


def citation_attachment(item, meta):
    available = {a['key'] for a in item['attachments'] if a.get('contentType') == 'application/pdf'}
    source = meta['fulltext_source']
    if source.startswith('web-api:attachment:'):
        candidate = source.rsplit(':', 1)[1]
    else:
        # With multiple files the index does not identify which one was used.
        candidate = meta.get('attachment_keys')
    return candidate if candidate in available else None


def read_groups(collection, items):
    grouped = defaultdict(list)
    offset = 0
    while True:
        batch = collection.get(
            where={'$and': [{'has_fulltext': True}, {'group_id': 0}]},
            limit=256,
            offset=offset,
            include=['metadatas', 'embeddings', 'documents'],
        )
        if not batch['ids']:
            return grouped
        offset += len(batch['ids'])
        for key, meta, vec, doc in zip(
            batch['ids'], batch['metadatas'], batch['embeddings'], batch['documents'], strict=True
        ):
            paper = meta.get('parent_item_key')
            if paper in items and paper == meta.get('item_key') and meta.get('fulltext_source') and doc:
                grouped[paper].append(dict(meta, id=key, vector=vec, **{'chroma:document': doc}))


def scan(lib):
    records, vectors = [], []
    dimension = 1024
    with TemporaryDirectory(prefix='rainy-zotero-index-') as tmp:
        snapshot = Path(tmp) / 'index'
        source_version = make_snapshot(snapshot)
        with sqlite3.connect((snapshot / 'chroma.sqlite3').as_uri() + '?mode=ro', uri=True) as db:
            layouts = db.execute("""SELECT name, dimension, schema_str FROM collections
                                    WHERE name IN ('zotero_library', 'zotero_library_passages') AND dimension IS NOT NULL
                                    ORDER BY name""").fetchall()
            if not layouts:
                raise SearchError(503, 'passage_index_unavailable')
        client = chromadb.PersistentClient(path=str(snapshot), settings=Settings(anonymized_telemetry=False))
        try:
            grouped = {}
            for name, size, schema in layouts:
                metric = json.loads(schema)['defaults']['float_list']['vector_index']['config']['space']
                if metric != 'l2' or size != dimension:
                    raise SearchError(503, 'embedding_model_mismatch')
                collection = client.get_collection(name=name, embedding_function=None)
                for paper, rows in read_groups(collection, lib.items).items():
                    # During a split-index migration some papers still live in the old collection.
                    # Prefer a complete newer set; never splice passages from two article versions.
                    indices = {r.get('chunk_index') for r in rows}
                    expected = rows[0].get('n_chunks')
                    if expected == len(rows) and indices == set(range(len(rows))):
                        grouped[paper] = rows
            for key, rows in grouped.items():
                item = lib.detail(key)
                rows.sort(key=lambda r: r['chunk_index'])
                try:
                    boundary = catalog_boundary(rows, item)
                except ValueError:
                    # Zotero's PDF extractor records physical page breaks. When the abstract
                    # has since changed, page two and later are still identified as source text.
                    boundary = next(
                        (
                            m['char_start']
                            for m in rows
                            if m.get('fulltext_source') == 'pdf' and (m.get('page') or 0) >= 2
                        ),
                        None,
                    )
                    if boundary is None:
                        continue
                for m in rows:
                    start, end, chunk = m['char_start'], m['char_end'], m['chunk_index']
                    if end <= boundary:
                        continue
                    doc = m['chroma:document']
                    if start < boundary:
                        # Chroma strips window-edge whitespace. Anchor offsets to the end of
                        # the verified metadata prefix rather than returning a mixed quotation.
                        before, sep, body = doc.partition('\n\n')
                        if not sep or abs(len(before) + 2 - (boundary - start)) > 2:
                            continue
                        doc = body.strip()
                        start = boundary
                    if not doc.strip():
                        continue
                    page = m.get('page')
                    page = page if isinstance(page, int) and page > 0 else None
                    locator = (f'PDF 第 {page} 页起 · ' if page else '') + f'索引片段 {chunk + 1}'
                    record = {
                        'id': m['id'],
                        'itemKey': key,
                        'page': page,
                        'locator': locator,
                        'text': doc,
                        'chunkIndex': chunk,
                        'charStart': start,
                        'charEnd': end,
                        'source': m['fulltext_source'].split(':', 1)[0],
                    }
                    attachment = citation_attachment(item, m)
                    if attachment:
                        record['attachmentKey'] = attachment
                    records.append(record)
                    vectors.append(m['vector'])
        finally:
            client.close()
        if source_version != signature(LIVE):
            raise SearchError(503, 'index_changing')
    matrix = np.asarray(vectors, dtype=np.float32).reshape(-1, dimension)
    if not np.isfinite(matrix).all():
        raise SearchError(503, 'passage_index_unavailable')
    return records, matrix


@lru_cache(maxsize=1)
def index(lib, catalog_version, index_version):
    return scan(lib)


def search(lib, query, collection):
    query = validate_query(query)
    if not isinstance(collection, str) or collection not in lib.members:
        raise SearchError(400, 'invalid_collection')
    members = lib.members[collection]
    sig = tuple(sorted(signature(LIVE).items()))
    records, matrix = index(lib, lib.version, sig)
    rows = [i for i, row in enumerate(records) if row['itemKey'] in members]
    coverage = {
        'totalItems': len(members),
        'indexedItems': len({records[i]['itemKey'] for i in rows}),
        'passages': len(rows),
    }
    hits = []
    if rows:
        if query in EXAMPLES and QUERY_VECTORS.is_file():
            vec = np.load(QUERY_VECTORS, allow_pickle=False)[EXAMPLES.index(query)]
        elif MODEL is None:
            raise SearchError(503, 'embedding_provider_not_configured')
        else:
            vec = asyncio.run(query_embedding(query, MODEL, matrix.shape[1]))
        hits = ranked_records(records, matrix, rows, vec.astype('float64'))
        for hit in hits:
            item = lib.items[hit['itemKey']]
            hit['title'], hit['doi'] = item['title'], item['fields'].get('DOI')
        for key in {h['itemKey'] for h in hits if h.get('attachmentKey') and h.get('page')}:
            files = {a['key']: a for a in lib.detail(key)['attachments'] if a['stored'] and a['localAvailable']}
            for hit in hits:
                if hit['itemKey'] == key and hit.get('attachmentKey') in files:
                    hit['filename'] = files[hit['attachmentKey']]['filename']
    return {'results': hits, 'coverage': coverage, 'scoreLabel': False}
