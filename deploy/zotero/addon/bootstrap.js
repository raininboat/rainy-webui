"use strict";

const route = "/rainy/library/sync";
let pending = null;

function response(status, payload) {
  return [status, "application/json", JSON.stringify(payload)];
}

function pendingText(libraryID) {
  return Zotero.DB.columnQueryAsync(
    "SELECT fulltextItems.itemID FROM fulltextItems JOIN items USING (itemID) "
      + "WHERE items.libraryID = ? AND fulltextItems.synced = ?",
    [libraryID, Zotero.Fulltext.SYNC_STATE_TO_PROCESS]
  );
}

async function syncLibrary() {
  const libraryID = Zotero.Libraries.userLibraryID;
  const previousPending = new Set(await pendingText(libraryID));
  let failed = false;
  const result = await Zotero.Sync.Runner.sync({
    background: true,
    libraries: [libraryID],
    onError(error) {
      failed = true;
      Zotero.logError(error);
    },
  });
  if (failed || result === false) return response(503, {error: "zotero_sync_failed"});

  // Zotero also starts this drain asynchronously on the sync-finish event.
  // An already-running drain returns immediately, so check newly queued text.
  await Zotero.Fulltext.processSyncedContentNow();
  const deadline = Date.now() + 30_000;
  while ((await pendingText(libraryID)).some(id => !previousPending.has(id))) {
    if (Date.now() >= deadline) return response(409, {error: "desktop_text_pending"});
    await Zotero.Promise.delay(500);
  }
  return response(200, {synced: true});
}

class SyncLibrary {
  supportedMethods = ["POST"];
  supportedDataTypes = ["application/json"];

  async init({method, data, headers}) {
    if (!headers || !/^(?:localhost|127\.0\.0\.1|\[::1\])(?::\d+)?$/i.test(headers.host || "")
        || "origin" in headers || "sec-fetch-site" in headers) {
      return response(403, {error: "forbidden"});
    }
    if (method !== "POST" || !data || typeof data !== "object" || Array.isArray(data)
        || Object.keys(data).length) {
      return response(400, {error: "invalid_request"});
    }

    await Zotero.initializationPromise;
    const path = PathUtils.join(Zotero.DataDirectory.dir, ".rainy-webui-sync-token");
    const token = (await IOUtils.readUTF8(path).catch(() => "")).trim();
    if (!/^[0-9a-f]{64}$/.test(token) || headers["x-rainy-zotero-sync"] !== token) {
      return response(403, {error: "forbidden"});
    }

    if (!pending) {
      pending = syncLibrary().catch(error => {
        Zotero.logError(error);
        return response(503, {error: "zotero_sync_failed"});
      }).finally(() => { pending = null; });
    }
    return pending;
  }
}

function startup() {
  Zotero.Server.Endpoints[route] = SyncLibrary;
}

function shutdown() {
  if (Zotero.Server.Endpoints[route] === SyncLibrary) delete Zotero.Server.Endpoints[route];
}
