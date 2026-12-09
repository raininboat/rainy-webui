// Load children before parents so the browser discovers the same module graph.
// Every request still uses the release URL and the existing SSO gateway.
(() => {
  const graph = __STATIC_DEPENDENCIES__;
  const base = new URL("/_app/immutable-__RELEASE__/", location.origin);
  const authModule = new URL("__AUTH_MODULE__", base);
  const version = __BUILD_VERSION__;
  const loads = new Map();
  const imports = new Map();
  const warmFailures = new Map();
  const blocked = new Map();
  const enforcedCsp = new Set();
  const overdue = new Set();
  const moduleQueue = [];
  const styleQueue = [];
  const maxActive = 8;
  const maxActiveStyles = 4;
  const timeout = 15000;
  let active = 0;
  let activeStyles = 0;
  let authCheck;
  let versionCheck;
  let warming = false;
  let starting = false;
  let slowBoot;
  const supportsModules = document.createElement("link").relList.supports("modulepreload");
  performance.setResourceTimingBufferSize?.(1000);

  class AssetError extends Error {
    constructor(url, kind, { cause, status, updated } = {}) {
      super("Cannot load " + url.pathname + (status ? " (HTTP " + status + ")" : ""), { cause });
      this.url = url;
      this.kind = kind;
      this.updated = updated;
    }
  }

  function asset(value, from = location.href) {
    const url = new URL(value, from);
    if (!url.href.startsWith(base.href) || url.search || url.hash) return;
    if (Object.hasOwn(graph, url.href.slice(base.href.length)) || url.pathname.endsWith(".css")) {
      return url;
    }
  }

  function dependencies(url) {
    return (graph[url.href.slice(base.href.length)] || []).map(name => new URL(name, base));
  }

  function statusPanel(scope, url, text, alert = true) {
    let panel = document.getElementById("rainy-" + scope + "-status");
    if (!panel) {
      panel = document.createElement("aside");
      panel.id = "rainy-" + scope + "-status";
      const vertical = scope === "route" ? "top:1rem;" : "bottom:1rem;";
      panel.style.cssText = "position:fixed;z-index:10000;left:1rem;right:1rem;pointer-events:none;" + vertical +
        "margin:auto;max-width:42rem;padding:1rem;background:#18181b;color:#fff;" +
        "border:1px solid #71717a;border-radius:.5rem;overflow-wrap:anywhere";
      document.body.appendChild(panel);
    }
    panel.setAttribute("role", alert ? "alert" : "status");
    panel.textContent = [text, url?.pathname].filter(Boolean).join(" ");
    return panel;
  }

  function failureMessage(error, startup) {
    if (error.updated) return "聊天页面已有新版本，请手动刷新页面。";
    return startup ? "聊天页面启动失败，请手动刷新页面。" : "页面组件加载失败，请手动刷新页面。";
  }

  function updateSlowBoot() {
    if (!starting || overdue.size === 0) {
      slowBoot?.remove();
      slowBoot = undefined;
      return;
    }
    const [url] = overdue;
    slowBoot = statusPanel("startup", url, "页面组件仍在加载。若等待时间过长，可以手动刷新页面。", false);
  }

  document.addEventListener("securitypolicyviolation", event => {
    if (event.disposition === "enforce" && asset(event.blockedURI)) {
      enforcedCsp.add(event.blockedURI);
    }
  });

  function pump() {
    while (active < maxActive) {
      const style = moduleQueue.length === 0;
      if (style && (styleQueue.length === 0 || activeStyles === maxActiveStyles)) return;
      const next = (style ? styleQueue : moduleQueue).shift();
      active++;
      if (style) activeStyles++;
      next().finally(() => {
        active--;
        if (style) activeStyles--;
        pump();
      });
    }
  }

  function fetchLink(url, css) {
    return new Promise((resolve, reject) => {
      const queue = css ? styleQueue : moduleQueue;
      const queued = performance.now();
      queue.push(async () => {
        const link = document.createElement("link");
        link.rel = css ? "stylesheet" : "modulepreload";
        link.crossOrigin = "anonymous";
        link.href = url.href;
        const nonce = document.querySelector("meta[property=csp-nonce]")?.nonce;
        if (nonce) link.nonce = nonce;
        const started = performance.now();
        performance.measure("rainy-module-queue", { start: queued, end: started, detail: url.pathname });
        const result = new Promise((ok, fail) => {
          const timer = setTimeout(() => {
            overdue.add(url);
            updateSlowBoot();
            finish(new AssetError(url, "transient"));
          }, timeout);
          function finish(error) {
            clearTimeout(timer);
            link.onload = link.onerror = null;
            if (error) {
              link.remove();
              fail(error);
            } else {
              ok();
            }
          }
          link.onload = () => finish();
          link.onerror = () => finish(new AssetError(url, "unknown"));
          document.head.appendChild(link);
        });
        try {
          await result;
          resolve();
        } catch (error) {
          // Free the preload slot while classifying the failure.
          reject({ error, started });
        }
      });
      pump();
    });
  }

  async function readJson(url, read) {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 3000);
    try {
      const response = await fetch(url, {
        cache: "no-store", credentials: "same-origin", signal: controller.signal
      });
      return await read(response);
    } finally {
      clearTimeout(timer);
    }
  }

  async function checkAuthSession() {
    let expired;
    try {
      expired = await readJson("/api/config", async response =>
        response.status === 401 && (await response.json()).code === "session_expired"
      );
    } catch {
      // Keep the normal route loader available if the status check fails.
      return;
    }
    if (expired) {
      // A document request can start the existing Passkey handoff for this tab.
      // Keep its auth modules out of the browser's module map until then.
      location.reload();
      await new Promise(() => {});
    }
  }

  function checkSession() {
    authCheck ??= checkAuthSession().finally(() => { authCheck = undefined; });
    return authCheck;
  }

  function releaseHasChanged() {
    versionCheck ??= readJson("/_app/version.json", async response => {
      const current = response.ok && (await response.json()).version;
      return typeof current === "string" && current !== version;
    })
      .catch(() => false)
      .finally(() => { versionCheck = undefined; });
    return versionCheck;
  }

  function relatedAssets(url, walk) {
    const related = new Map([[url.href, url]]);
    if (walk) {
      for (const current of related.values()) {
        for (const dep of dependencies(current)) related.set(dep.href, dep);
      }
    }
    return related;
  }

  async function classify(error, url, started, native) {
    if (native && (error?.name !== "TypeError" ||
      !/failed to fetch dynamically imported module|error loading dynamically imported module|importing a module script failed|mime type|content.security.policy/i.test(error.message))) {
      return error; // Evaluation and syntax errors must propagate without retries.
    }

    // SecurityPolicyViolationEvent may follow the link error in the event queue.
    await new Promise(resolve => setTimeout(resolve, 0));
    const related = relatedAssets(url, native);
    for (const current of related.values()) {
      if (enforcedCsp.has(current.href)) return new AssetError(current, "blocked", { cause: error });
    }

    for (const entry of performance.getEntriesByType("resource").reverse()) {
      const current = related.get(entry.name);
      if (!current || entry.startTime < started) continue;
      const status = entry.responseStatus;
      if (status === 401 || status === 403) {
        await checkSession();
        return new AssetError(current, "blocked", { cause: error, status });
      }
      // Link and import errors do not expose Retry-After. Stop on an observed 429.
      if (status === 429) return new AssetError(current, "blocked", { cause: error, status });
      if (status === 404) {
        const updated = await releaseHasChanged();
        return new AssetError(current, "blocked", { cause: error, status, updated });
      }
      if (status === 408 || (status >= 500 && status <= 599 && ![501, 505, 511].includes(status))) {
        return new AssetError(current, "transient", { cause: error, status });
      }
      if (status >= 400) return new AssetError(current, "blocked", { cause: error, status });
      const mime = entry.contentType?.split(";")[0];
      if (mime && (current.pathname.endsWith(".css") ? mime !== "text/css" :
        !/^(?:text|application)\/(?:x-)?(?:javascript(?:1\.[0-5])?|ecmascript|jscript|livescript)$/.test(mime))) {
        return new AssetError(current, "blocked", { cause: error });
      }
    }

    const kind = /mime type|content.security.policy/i.test(error.message) ? "blocked" : "transient";
    return new AssetError(url, kind, { cause: error });
  }

  async function retry(load, canRetry) {
    try {
      return await load();
    } catch (error) {
      if (error?.kind !== "transient" || !canRetry()) throw error;
      await waitForRetry(error);
      return load();
    }
  }

  async function waitForRetry(error) {
    if (navigator.onLine === false) throw error;
    await new Promise(resolve => setTimeout(resolve, 650 + Math.random() * 250));
    if (navigator.onLine === false) throw error;
  }

  function preload(url, required) {
    const key = url.href;
    if (blocked.has(key)) return Promise.reject(blocked.get(key));
    const current = loads.get(key);
    const deps = dependencies(url);
    if (current) {
      if (required && !current.required) {
        current.required = true;
        for (const dep of deps) preload(dep, true).catch(() => {});
      }
      return current.promise;
    }

    const css = url.pathname.endsWith(".css");
    if (!css && !supportsModules) return Promise.resolve();
    const record = { required };
    const request = async () => {
      try {
        await fetchLink(url, css);
      } catch ({ error, started }) {
        throw await classify(error, url, started, false);
      }
    };
    record.promise = Promise.all(deps.map(dep => preload(dep, required)))
      .then(() => retry(request, () => record.required))
      .then(() => { warmFailures.delete(key); })
      .catch(error => {
        if (loads.get(key) === record) loads.delete(key);
        if (!record.required) warmFailures.set(key, error);
        if (error.kind === "blocked") blocked.set(error.url.href, error);
        throw error;
      })
      .finally(() => {
        if (overdue.delete(url)) updateSlowBoot();
      });
    loads.set(key, record);
    return record.promise;
  }

  function warm(url) {
    return warmFailures.has(url.href) ? Promise.reject(warmFailures.get(url.href)) : preload(url, false);
  }

  async function importAsset(url, run, files) {
    const styles = files.filter(file => file.pathname.endsWith(".css"));
    const hints = files.filter(file => !file.pathname.endsWith(".css"));
    if (url?.href === authModule.href || hints.some(hint => hint.href === authModule.href)) await checkSession();

    const [, results] = await Promise.all([
      Promise.all(styles.map(file => preload(file, true))),
      Promise.allSettled(hints.map(warm))
    ]);
    if (!url) return run();

    const resources = relatedAssets(url, true);
    const failure = Array.from(resources.keys(), href => blocked.get(href)).find(Boolean);
    if (failure) throw failure;
    // A failed optional hint can hand off to a real import on demand. The
    // import is already the recovery attempt in that case.
    const failedHint = results.find(result =>
      result.status === "rejected" && resources.has(result.reason.url.href)
    )?.reason || Array.from(resources.keys(), href => warmFailures.get(href)).find(Boolean);
    if (failedHint) await waitForRetry(failedHint);
    return retry(async () => {
      const started = performance.now();
      const timer = setTimeout(() => {
        overdue.add(url);
        updateSlowBoot();
      }, timeout);
      try {
        return await import(url.href);
      } catch (error) {
        const failure = await classify(error, url, started, true);
        if (failure?.kind === "blocked") blocked.set(failure.url.href, failure);
        throw failure;
      } finally {
        clearTimeout(timer);
        overdue.delete(url);
        updateSlowBoot();
      }
    }, () => !failedHint);
  }

  window.rainyImport = (run, files, from) => {
    // Vite's generated thunk contains a single literal import, possibly wrapped
    // to select exports. The CSS-only thunk has no import.
    const target = /\bimport\(["'](\.{1,2}\/[^"'\s]+\.js)["']\)/.exec(run.toString())?.[1];
    const url = target && asset(target, from);
    const assets = files.map(file => asset(file, from)).filter(Boolean);
    if (warming) {
      if (url?.href === authModule.href || assets.some(file => file.href === authModule.href)) {
        return Promise.resolve();
      }
      return Promise.allSettled([...assets, ...(url ? [url] : [])].map(warm));
    }

    if (!url) return importAsset(undefined, run, assets);
    const key = url.href;
    let task = imports.get(key);
    if (!task) {
      task = importAsset(url, run, assets).catch(error => {
        if (imports.get(key) === task) imports.delete(key);
        throw error;
      });
      imports.set(key, task);
    } else {
      const styles = assets.filter(file => file.pathname.endsWith(".css"));
      task = Promise.all([task, ...styles.map(file => preload(file, true))]);
    }
    // Preserve the individual thunk's return shape. The module is now in the
    // browser's module map, so its original import performs no extra request.
    return task.then(run);
  };

  window.rainyWarmCode = run => {
    warming = true;
    try {
      return run();
    } finally {
      warming = false;
    }
  };
  window.rainyIsAssetError = error => error instanceof AssetError;
  window.rainyShowRouteFailure = error => {
    console.warn(error);
    statusPanel("route", error.url, failureMessage(error, false));
  };
  window.rainyClearRouteFailure = () => document.getElementById("rainy-route-status")?.remove();

  window.rainyStart = async (hints, entries, start) => {
    starting = true;
    try {
      const assets = hints.map(url => asset(url)).filter(Boolean);
      // Hand failed JS hints over to the entry import. Browsers can reuse a
      // failed modulepreload even after its link has been removed.
      const modules = await Promise.all(entries.map(async value => {
        const url = asset(value);
        try {
          return await importAsset(url, undefined, assets);
        } catch (error) {
          if (error instanceof AssetError) throw error;
          throw new AssetError(url, "execution", { cause: error });
        }
      }));
      await start(modules);
    } catch (error) {
      console.warn(error);
      starting = false;
      updateSlowBoot();
      statusPanel("startup", error?.url, failureMessage(error || {}, true));
    } finally {
      starting = false;
      updateSlowBoot();
    }
  };
})();
