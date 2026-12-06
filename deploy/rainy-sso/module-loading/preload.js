// Preload in dependency order so the browser's module map contains each child
// before it discovers a parent. The SSO gateway authenticates every response.
(() => {
  const graph = __STATIC_DEPENDENCIES__;
  const base = new URL("/_app/immutable-__RELEASE__/", location.origin);
  const authModule = new URL("__AUTH_MODULE__", base);
  const loads = new Map();
  const moduleQueue = [];
  const styleQueue = [];
  const maxActive = 8;
  const maxActiveStyles = 4;
  let active = 0;
  let activeStyles = 0;
  let authCheck;
  const supportsModules = document.createElement("link").relList.supports("modulepreload");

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
      queue.push(() => new Promise(done => {
        const link = document.createElement("link");
        link.rel = css ? "stylesheet" : "modulepreload";
        link.crossOrigin = "anonymous";
        link.href = url;
        const nonce = document.querySelector("meta[property=csp-nonce]")?.nonce;
        if (nonce) link.nonce = nonce;
        link.onload = () => { resolve(); done(); };
        link.onerror = () => { reject(new Error("Cannot load " + new URL(url).pathname)); done(); };
        document.head.appendChild(link);
      }));
      pump();
    });
  }
  function load(url) {
    const key = url.href;
    if (loads.has(key)) return loads.get(key);
    const css = url.pathname.endsWith(".css");
    const relative = key.startsWith(base.href) ? key.slice(base.href.length) : null;
    if (relative === null || (!css && !supportsModules)) return Promise.resolve();
    const deps = graph[relative] || [];
    const promise = Promise.all(deps.map(name => load(new URL(name, base))))
      .then(() => fetchLink(key, css));
    loads.set(key, promise);
    return promise;
  }
  async function checkAuthSession() {
    let expired;
    try {
      const response = await fetch("/api/config", { cache: "no-store", credentials: "same-origin" });
      expired = response.status === 401 && (await response.json()).code === "session_expired";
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

  window.rainyPreload = async urls => {
    const assets = urls.map(url => new URL(url, location.href));
    if (assets.some(url => url.href === authModule.href)) {
      authCheck ??= checkAuthSession().finally(() => { authCheck = undefined; });
      await authCheck;
    }
    await Promise.all(assets.map(load));
  };
})();
