"""Search the selected Zotero subtree using a read-only snapshot of its passage vectors."""

import asyncio
from functools import lru_cache
import hashlib
import json
from pathlib import Path
from urllib.parse import urlsplit

import httpx
import numpy as np


INDEX = Path.home() / '.local/share/rainy-zotero-sidebar'
CONFIG = Path.home() / '.config/zotero-mcp/config.json'
MAX_QUERY = 1000
LIMIT = 8
HEADERS = {'Cache-Control': 'no-store', 'X-Rainy-Zotero-Search': '1'}


class SearchError(Exception):
    def __init__(self, status, code):
        super().__init__(code)
        self.status, self.code = status, code


def validate_query(query):
    if not isinstance(query, str) or not (1 <= len(query.strip()) <= MAX_QUERY):
        raise SearchError(400, 'invalid_query')
    if any((ord(c) < 32 and c not in '\r\n\t') or 0xD800 <= ord(c) <= 0xDFFF for c in query):
        raise SearchError(400, 'invalid_query')
    return query.strip()


def index_signature(directory):
    try:
        return tuple(
            (s.st_ino, s.st_mtime_ns, s.st_size)
            for s in ((directory / name).stat() for name in ('passages.json', 'vectors.npy'))
        )
    except OSError:
        raise SearchError(503, 'passage_index_unavailable') from None


@lru_cache(maxsize=2)
def load_snapshot(directory, signature):
    """Each replacement of either installed file gets a fresh validated cache entry."""
    try:
        if signature[0][2] > 128 * 1024**2 or signature[1][2] > 1024**3:
            raise ValueError
        meta = json.loads((directory / 'passages.json').read_bytes())
        vector_path = directory / 'vectors.npy'
        with vector_path.open('rb') as file:
            if hashlib.file_digest(file, 'sha256').hexdigest() != meta['vectorsSHA256']:
                raise ValueError
        vectors = np.load(vector_path, mmap_mode='r', allow_pickle=False)
        recs = meta['records']
        if (
            meta['metric'] != 'l2'
            or not isinstance(meta['model'], str)
            or not meta['model']
            or not 1 <= meta['dimension'] <= 8192
            or vectors.dtype != np.dtype('float32')
            or vectors.shape != (len(recs), meta['dimension'])
            or not vectors.flags.c_contiguous
        ):
            raise ValueError
        # Bound temporary memory even if a later snapshot contains many more passages.
        if any(not np.isfinite(vectors[start : start + 256]).all() for start in range(0, len(recs), 256)):
            raise ValueError
        parents = {f['key']: f['parentCollection'] for f in meta['folders']}
        if len(parents) != len(meta['folders']) or parents[meta['rootKey']] not in (None, False):
            raise ValueError
        subtrees = {key: {key} for key in parents}
        for key in parents:
            seen = {key}
            cursor = key
            while cursor != meta['rootKey']:
                cursor = parents[cursor]
                if cursor not in parents or cursor in seen:
                    raise ValueError
                seen.add(cursor)
                subtrees[cursor].add(key)
        items = meta['items']
        if any(
            not isinstance(v['collections'], list) or not set(v['collections']) <= set(parents) for v in items.values()
        ):
            raise ValueError
        ids = set()
        for r in recs:
            if (
                r['itemKey'] not in items
                or not isinstance(r['id'], str)
                or r['id'] in ids
                or not isinstance(r['text'], str)
                or not r['text'].strip()
            ):
                raise ValueError
            ids.add(r['id'])
        if index_signature(directory) != signature:
            raise ValueError
        return meta, vectors, subtrees
    except (ValueError, TypeError, IndexError, KeyError, OSError, OverflowError):
        raise SearchError(503, 'passage_index_invalid') from None


def collection_scope(meta, subtrees, collection):
    if not isinstance(collection, str) or collection not in subtrees:
        raise SearchError(400, 'unknown_collection')
    subtree = subtrees[collection]
    members = {k for k, v in meta['items'].items() if subtree.intersection(v['collections'])}
    rows = [i for i, r in enumerate(meta['records']) if r['itemKey'] in members]
    covered = {meta['records'][i]['itemKey'] for i in rows}
    return rows, {'indexedItems': len(covered), 'totalItems': len(members), 'passages': len(rows)}


async def query_embedding(query, model, dimension, config_path=CONFIG, transport=None):
    try:
        semantic = json.loads(Path(config_path).read_bytes())['semantic_search']
        cfg = semantic['embedding_config']
        if semantic['embedding_model'] != 'openai' or cfg['model_name'] != model:
            raise SearchError(503, 'embedding_model_mismatch')
        if cfg.get('dimensions', dimension) != dimension:
            raise SearchError(503, 'embedding_model_mismatch')
        token, url = cfg['api_key'], cfg['base_url']
        endpoint = urlsplit(url)
        if (
            endpoint.scheme != 'https'
            or not endpoint.hostname
            or endpoint.username is not None
            or endpoint.password is not None
            or endpoint.query
            or endpoint.fragment
            or not isinstance(token, str)
            or not token.strip()
        ):
            raise ValueError
    except (ValueError, KeyError, TypeError, OSError):
        raise SearchError(503, 'embedding_provider_not_configured') from None
    try:
        async with (
            asyncio.timeout(35),
            httpx.AsyncClient(
                trust_env=False, follow_redirects=False, timeout=httpx.Timeout(30, connect=5), transport=transport
            ) as client,
        ):
            async with client.stream(
                'POST',
                url.rstrip('/') + '/embeddings',
                headers={'Authorization': 'Bearer ' + token},
                json={'model': model, 'input': [query], 'encoding_format': 'float'},
            ) as reply:
                if reply.status_code == 429:
                    raise SearchError(429, 'embedding_rate_limited')
                if reply.status_code != 200:
                    raise SearchError(502, 'embedding_provider_failed')
                raw = bytearray()
                async for chunk in reply.aiter_bytes():
                    if len(raw) + len(chunk) > 1024**2:
                        raise SearchError(502, 'unexpected_embedding_response')
                    raw.extend(chunk)
        body = json.loads(raw)
        if body.get('model') != model:
            raise SearchError(502, 'embedding_model_mismatch')
        data = body['data']
        if len(data) != 1 or data[0].get('index', 0) != 0:
            raise ValueError
        vector = np.asarray(data[0]['embedding'])
        if vector.shape != (dimension,) or vector.dtype.kind not in 'fiu':
            raise ValueError
        vector = vector.astype('float64')
        if not np.isfinite(vector).all() or not np.any(vector):
            raise ValueError
        return vector
    except (TimeoutError, httpx.TimeoutException):
        raise SearchError(504, 'embedding_timeout') from None
    except httpx.RequestError:
        raise SearchError(502, 'embedding_provider_failed') from None
    except (KeyError, TypeError, IndexError, ValueError, AttributeError, OverflowError):
        raise SearchError(502, 'unexpected_embedding_response') from None


def ranked_records(records, vectors, rows, query_vec):
    # Evaluate every in-scope vector; no whole-library top-k is filtered after the fact.
    distances = np.empty(len(rows), dtype='float64')
    for start in range(0, len(rows), 256):
        indices = rows[start : start + 256]
        difference = vectors[indices].astype('float64') - query_vec
        distances[start : start + len(indices)] = np.einsum('ij,ij->i', difference, difference)
    hits, seen_text = [], set()
    for pos in np.argsort(distances, kind='stable'):
        record = records[rows[pos]]
        identity = ' '.join(record['text'].split()).casefold()
        if identity in seen_text:
            continue
        seen_text.add(identity)
        hits.append(
            {
                field: record[field]
                for field in (
                    'id',
                    'itemKey',
                    'title',
                    'text',
                    'page',
                    'locator',
                    'source',
                    'attachmentKey',
                    'chunkIndex',
                    'charStart',
                    'charEnd',
                )
                if field in record
            }
        )
        if len(hits) == LIMIT:
            break
    return hits


def rank_vector(query_vector, collection, *, index_dir=INDEX):
    """Use an already obtained query vector locally, with the same scope and ordering."""
    directory = Path(index_dir)
    meta, vectors, subtrees = load_snapshot(directory, index_signature(directory))
    rows, coverage = collection_scope(meta, subtrees, collection)
    vec = np.asarray(query_vector)
    if vec.shape != (meta['dimension'],) or vec.dtype.kind not in 'fiu' or not np.isfinite(vec).all():
        raise SearchError(400, 'invalid_query_vector')
    hits = ranked_records(meta['records'], vectors, rows, vec.astype('float64'))
    return {'results': hits, 'coverage': coverage, 'scoreLabel': False}


async def search_passages(query, collection, *, index_dir=INDEX, config_path=CONFIG, transport=None):
    """Submit one explicit query and return the nearest passages in the named subtree."""
    query = validate_query(query)
    directory = Path(index_dir)
    signature = index_signature(directory)
    meta, vectors, subtrees = await asyncio.to_thread(load_snapshot, directory, signature)
    rows, coverage = collection_scope(meta, subtrees, collection)
    hits = []
    if rows:
        vector = await query_embedding(query, meta['model'], meta['dimension'], config_path, transport)
        hits = await asyncio.to_thread(ranked_records, meta['records'], vectors, rows, vector)
    return {'results': hits, 'coverage': coverage, 'scoreLabel': False}


def build_router(verified_user, find_connection, machine_url, workspace_policy):
    from fastapi import APIRouter, Depends, Request
    from fastapi.responses import JSONResponse

    router = APIRouter()
    slots = asyncio.Semaphore(2)

    @router.post('/rainy-workspace/zotero/passages/search', include_in_schema=False)
    async def search(request: Request, user=Depends(verified_user)):
        try:
            if not workspace_policy.same_origin(request) or request.headers.getlist('x-rainy-zotero-search') != ['1']:
                raise SearchError(403, 'same_origin_required')
            connection = await find_connection(user, workspace_policy.MACHINE, request=request)
            if not connection or machine_url(connection) not in workspace_policy.LOCAL_MACHINES:
                raise SearchError(404, 'workspace_unavailable')
            if request.headers.get('content-type', '').split(';')[0].strip().lower() != 'application/json':
                raise SearchError(415, 'json_required')
            raw = bytearray()
            async for chunk in request.stream():
                if len(raw) + len(chunk) > 16 * 1024:
                    raise SearchError(413, 'query_too_large')
                raw.extend(chunk)
            try:
                body = json.loads(raw)
            except (ValueError, UnicodeError, RecursionError):
                raise SearchError(400, 'invalid_search') from None
            if not isinstance(body, dict) or body.keys() != {'query', 'collection'}:
                raise SearchError(400, 'invalid_search')
            if slots.locked():
                raise SearchError(429, 'search_busy')
            async with slots:
                result = await search_passages(body['query'], body['collection'])
            return JSONResponse(result, headers=HEADERS)
        except SearchError as e:
            return JSONResponse({'error': e.code}, status_code=e.status, headers=HEADERS)

    return router
