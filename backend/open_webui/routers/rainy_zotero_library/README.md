# Workspace Zotero integration

The chat toolbar is served from `static/static/rainy-zotero-toolbar.js` by Open WebUI. The panel module loads on demand and calls the chat-scoped Functions router. The router checks the current user's write access to the chat and access to the private workspace machine. Keep the existing `rainy_zotero` Action active and global when migrating the WebUI database. `action.py` is the corresponding Action source for a fresh installation.

The existing Zotero library, configured Zotero MCP index, and desktop wake socket stay on the host. The WebUI process uses the existing zotero-cli Python environment at `~/.local/share/zotero-cli/venv/bin/python`. Missing PDFs can be requested through the desktop Zotero add-on when it has been enabled.

Before switching the deployment, provision `queries.json` and `queries.npy` from the running installation's `rainy_zotero_library/` in the service account's private `~/.local/state/research-webui/zotero-assets/`. Set `RAINY_ZOTERO_ASSET_DIR` for a different location. The JSON pins the embedding model and supplies the optional example questions. The NumPy file caches the example vectors. Custom semantic search uses the embedding model pinned in the JSON and the existing Zotero MCP configuration. Without the JSON, the catalog remains available and semantic search requires configuration.

The tracked panel template has empty library and example data slots. Personal library snapshots, documents, credentials, and vectors belong in deployment storage outside this repository.

Use the service environment to set `RAINY_WEBUI_ORIGIN` when the adapter should
pin the site's browser origin. Set `RAINY_ZOTERO_STORAGE_DIR` when the Zotero
attachment directory differs from the service account's default Zotero storage.
