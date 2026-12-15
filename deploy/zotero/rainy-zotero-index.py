"""Run Zotero CLI's incremental updater and report incomplete runs to systemd."""

import json
from pathlib import Path

from zotero_mcp.cli import setup_zotero_environment


def main():
    setup_zotero_environment()
    from zotero_mcp.semantic_search import create_semantic_search

    config = Path.home() / '.config/zotero-mcp/config.json'
    search = create_semantic_search(str(config))
    stats = search.update_database(automatic=True, use_batch=False)
    counts = ('processed_items', 'added_items', 'updated_items', 'deleted_items', 'errors', 'duration')
    problems = ('error', 'fetch_failed_items', 'deletion_skipped_reason', 'skipped_reason')
    print(json.dumps({key: stats[key] for key in counts + problems if key in stats}, ensure_ascii=False))
    return int(any(stats.get(key) for key in ('errors', *problems)))


if __name__ == '__main__':
    raise SystemExit(main())
