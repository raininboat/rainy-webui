(() => {
  'use strict';
  // Rainy Zotero toolbar v3
  const idPattern = /^\/c\/([0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12})\/?$/i;
  const routeId = () => location.pathname.match(idPattern)?.[1];
  const endpoint = id => '/api/v1/functions/rainy-zotero/chats/' + encodeURIComponent(id);
  const hostURL = '/static/rainy-zotero-toolbar-panel.js';
  let chatId, check, requestedId, opening, errorHint = '', access = 'idle', scheduled = false;
  let importAttempt = 0;
  const button = document.createElement('button');
  button.type = 'button';
  button.id = 'rainy-zotero-toolbar';
  button.className = 'flex shrink-0 cursor-pointer items-center justify-center rounded-lg px-2 text-sm font-medium text-base-700 transition hover:bg-base-100 dark:text-base-200 dark:hover:bg-base-800';
  button.style.cssText = 'height:28px;white-space:nowrap;pointer-events:auto;-webkit-app-region:no-drag';
  button.setAttribute('aria-label', 'Zotero 文库');
  button.setAttribute('aria-controls', 'rainy-zotero-sidebar');

  function toolbar(shell) {
    const mainTab = document.querySelector('[data-panel-tab-bar] [aria-controls="chat-panel-main-chat-view"]');
    const tabs = mainTab?.closest('[data-panel-tab-bar]');
    if (tabs?.getClientRects().length) return tabs;
    const gradient = shell.querySelector('nav #navbar-bg-gradient-to-b');
    const controls = gradient?.nextElementSibling?.firstElementChild?.lastElementChild;
    return controls?.getClientRects().length ? controls : null;
  }

  async function checkAccess(id) {
    const pending = new AbortController();
    check = pending;
    access = 'checking';
    let status;
    try {
      const response = await fetch(endpoint(id), {
        credentials:'same-origin', cache:'no-store', redirect:'error', signal:pending.signal
      });
      status = response.status;
    } catch { /* A transient connection error can be retried from the button. */ }
    if (check !== pending) return;
    if (status === 204) {
      access = 'allowed';
    } else if (status === 401 || status === 403 || status === 404 || status === 200) {
      access = 'denied'; requestedId = null;
    } else {
      access = 'unavailable';
      if (requestedId === id) {
        requestedId = null;
        errorHint = '未能连接文库权限服务，点此重试。';
      }
    }
    schedule();
  }

  function sync() {
    const id = routeId();
    if (id !== chatId) {
      check?.abort(); check = null;
      chatId = id; access = 'idle'; errorHint = '';
      if (requestedId !== id) requestedId = null;
    }
    const shell = id && document.getElementById('chat-container');
    if (!shell) { button.remove(); return; }
    if (access === 'idle') checkAccess(id);
    const pane = shell.querySelector('[data-main-chat-pane]');
    const target = access !== 'denied' && !pane?.classList.contains('hidden') && toolbar(shell);
    if (!target) { button.remove(); return; }

    const panel = document.getElementById('rainy-zotero-sidebar');
    const expanded = !!panel?.rainyPanel?.matches(id, pane) && !panel.hidden;
    const waiting = requestedId === id && !expanded;
    const label = errorHint ? '重试文库' : waiting ? '正在打开…' : 'Zotero 文库';
    if (button.textContent !== label) button.textContent = label;
    button.title = errorHint || (expanded ? '收起 Zotero 文库' : '打开 Zotero 文库');
    button.setAttribute('aria-expanded', String(expanded));
    button.setAttribute('aria-busy', String(waiting));
    if (button.parentElement !== target) target.append(button);
    if (waiting && access === 'allowed' && !opening && pane && (!pane.dataset.chatId || pane.dataset.chatId === id)) {
      openCurrent(id, pane);
    }
  }

  function schedule() {
    if (scheduled) return;
    scheduled = true;
    // Mount with the native controls before paint. Coalesce ordinary chat updates per frame.
    const refresh = () => { scheduled = false; sync(); };
    if (!button.isConnected || chatId !== routeId()) queueMicrotask(refresh);
    else requestAnimationFrame(refresh);
  }

  function closed(id) {
    if (requestedId === id) requestedId = null;
    schedule();
  }

  async function openCurrent(id, pane) {
    opening = true;
    try {
      const url = new URL(hostURL, location.origin);
      if (importAttempt) url.searchParams.set('retry', String(importAttempt));
      let host;
      try { host = await import(url.href); }
      catch { importAttempt++; throw new Error('文库侧栏脚本加载失败，点此重新加载。'); }
      if (requestedId !== id || routeId() !== id || !pane.isConnected ||
          (pane.dataset.chatId && pane.dataset.chatId !== id) || pane.classList.contains('hidden')) return;
      const result = await host.openZotero({chat_id:id}, endpoint(id), () => closed(id));
      if (result !== true) throw new Error(result);
    } catch (error) {
      if (requestedId === id && routeId() === id) { requestedId = null; errorHint = error.message; }
    } finally { opening = false; schedule(); }
  }

  button.addEventListener('click', () => {
    const id = routeId();
    if (!id) return;
    const pane = document.querySelector('#chat-container [data-main-chat-pane]');
    const panel = document.getElementById('rainy-zotero-sidebar');
    if (panel?.rainyPanel?.matches(id, pane) && !panel.hidden) {
      panel.rainyPanel.close(); return;
    }
    requestedId = id; errorHint = '';
    if (access === 'unavailable') access = 'idle';
    sync();
  });

  new MutationObserver(records => {
    if (records.some(({target, attributeName}) => target !== button && !target.closest?.('.message-content') &&
        (attributeName !== 'class' || target.matches('[data-main-chat-pane]')))) schedule();
  }).observe(document.body, {childList:true, subtree:true, attributes:true,
    attributeFilter:['data-chat-id','aria-selected','hidden','class']});
  window.addEventListener('popstate', schedule);
  window.navigation?.addEventListener('currententrychange', schedule);
  window.addEventListener('resize', schedule);
  window.addEventListener('pageshow', schedule);
  window.addEventListener('online', () => {
    if (access === 'unavailable') { access = 'idle'; schedule(); }
  });
  schedule();
})();
