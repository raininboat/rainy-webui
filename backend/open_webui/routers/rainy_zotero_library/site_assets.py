"""Locate the site-specific Zotero search samples kept outside the WebUI source tree."""

import json
import os
from pathlib import Path


ASSET_DIR = Path(os.environ.get('RAINY_ZOTERO_ASSET_DIR', Path.home() / '.local/state/research-webui/zotero-assets'))
QUERY_VECTORS = ASSET_DIR / 'queries.npy'


def load_query_config():
    try:
        config = json.loads((ASSET_DIR / 'queries.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None, []
    if not isinstance(config, dict):
        return None, []
    model, queries = config.get('model'), config.get('queries', [])
    if not isinstance(model, str) or not model.strip():
        return None, []
    if not isinstance(queries, list) or not all(isinstance(query, str) for query in queries):
        return model, []
    return model, queries
