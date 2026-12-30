// Private tab memory is revalidated against the current chat before use.
let cachedLibrary = null;
let preferredWidth = null;

export async function openZotero(context, toolbarEndpoint, onClose) {
  const pane = document.querySelector('#chat-container [data-main-chat-pane]');
  const composer = () => pane?.querySelector('#chat-input');
  if (!pane || (pane.dataset.chatId && pane.dataset.chatId !== context.chat_id)) return "当前对话尚未就绪。";
  const route = location.pathname;
  if (route.startsWith('/c/') && route.split('/')[2] !== context.chat_id) return "对话已切换，请在当前聊天打开 Zotero 文库。";
  const existing = document.getElementById('rainy-zotero-sidebar');
  if (existing?.rainyPanel?.matches(context.chat_id, pane) && (!toolbarEndpoint || existing.rainyPanel.close)) {
    existing.rainyPanel.show(context, toolbarEndpoint);
    return true;
  }
  existing?.rainyPanel?.destroy();

  const chatShell = pane.closest('#chat-container');
  const nativePane = Array.from(chatShell.children).find(child => child === pane || child.contains(pane));
  if (!nativePane || !toolbarEndpoint) return '当前聊天布局尚未就绪。';
  const panel = document.createElement('aside');
  panel.hidden = true;
  panel.id = 'rainy-zotero-sidebar';
  panel.setAttribute('aria-label', 'Zotero 文库');
  const shadow = panel.attachShadow({mode:'open'});
  // The rail and its styles belong to this plugin; WebUI continues to own the chat layout and editor.
  const css = document.createElement('style');
  css.textContent = `
    :host{--surface:#fff;--line:#dbe1db;--grip:#728176;position:relative;display:flex;flex:0 0 var(--zotero-width,42%);min-width:0;height:100%;box-sizing:border-box;background:var(--surface);color:#17251e}
    :host([data-dark]){--surface:#1c1f1d;--line:#374139;--grip:#88968c;color:#eef1ee}
    :host([hidden]){display:none!important}
    iframe{display:block;flex:1 1 0;width:0;height:100%;min-width:0;border:0}
    .rail{flex:none;width:10px;cursor:col-resize;touch-action:none;user-select:none;display:grid;place-items:center;background:linear-gradient(to right,transparent 4px,var(--line) 4px,var(--line) 5px,transparent 5px)}
    .rail:after{content:'';height:32px;width:3px;background:var(--grip);border-radius:2px}
    .rail:focus-visible{outline:2px solid Highlight;outline-offset:-2px}
    .status{position:absolute;inset:0 0 0 10px;display:flex;align-items:center;justify-content:center;flex-wrap:wrap;align-content:center;background:var(--surface);text-align:center;font:14px system-ui}.status p{flex-basis:100%}
    .status[hidden]{display:none}
    .status button{font:inherit;color:inherit;background:transparent;border:1px solid GrayText;border-radius:6px;padding:4px 8px;margin:5px;cursor:pointer}
    :host([data-sheet]){position:fixed;inset:0;z-index:60;width:auto;height:100dvh}
    :host([data-sheet]) .rail{display:none}
  `;
  const rail = document.createElement('div');
  rail.className = 'rail'; rail.tabIndex = 0;
  rail.setAttribute('role','separator');
  rail.setAttribute('aria-orientation','vertical');
  rail.setAttribute('aria-label','Zotero 侧栏宽度');
  rail.title = '拖动调整宽度，双击恢复默认';
  const status = document.createElement('div');
  status.className='status'; status.setAttribute('role','status');
  const label = document.createElement('p');
  const retry = document.createElement('button');
  const closeButton = document.createElement('button');
  retry.type=closeButton.type='button'; retry.textContent='重试'; closeButton.textContent='关闭';
  status.append(label,retry,closeButton);
  const frame = document.createElement('iframe');
  frame.title='Zotero 文库'; frame.style.visibility='hidden';
  shadow.append(css,rail,status,frame);
  const dockStyle = document.createElement('style');
  dockStyle.textContent = '#chat-container[data-zotero-docked]{flex-direction:row!important}' +
    '#chat-container[data-zotero-docked]>[data-zotero-content]{flex:1 1 0%;min-width:0;width:0;position:relative;}';
  nativePane.setAttribute('data-zotero-content','');
  document.head.append(dockStyle);
  chatShell.append(panel);

  const sameChat = () => location.pathname===route && (!pane.dataset.chatId || pane.dataset.chatId===context.chat_id);
  const current = () => pane.isConnected && panel.isConnected && sameChat();
  const lifetime = new AbortController();
  let ready=false, loading=false, frameVersion=null, drag=null;
  const focusChat=() => composer()?.focus({preventScroll:true});
  function close() {
    panel.hidden=true; chatShell.removeAttribute('data-zotero-docked');onClose?.();
    if (current()) focusChat();
  }
  function destroy() {
    if (lifetime.signal.aborted) return;
    lifetime.abort(); resize.disconnect(); navigation.disconnect(); theme.disconnect();
    chatShell.removeAttribute('data-zotero-docked'); nativePane.removeAttribute('data-zotero-content');
    dockStyle.remove(); panel.remove();
  }
  function show(nextContext, nextEndpoint) {
    if (nextContext) { context=nextContext; toolbarEndpoint=nextEndpoint || null; }
    size(true); panel.hidden=false;
    if (!loading) load();
  }
  panel.rainyPanel={matches:(chatId, target)=>current() && chatId===context.chat_id && target===pane, show,close,destroy};
  closeButton.onclick=close;

  const errors={
    'download_timeout':'Zotero 下载超时，可以重试。',
    'attachment_unavailable':'Zotero 中找不到这个 PDF 附件。',
    'webdav_unavailable':'请在 VPS 的 Zotero 中验证 WebDAV 同步设置。',
    'download_failed':'Zotero 未能取回文件，请检查远程副本后重试。',
    'addon_unavailable':'请在 VPS 的 Zotero 中启用附件取回插件。',
    'zotero_unavailable':'未能连接 VPS 桌面的 Zotero，请稍后重试。',
    'search_busy':'正在处理其他检索，请稍后重试。',
    'embedding_rate_limited':'查询向量服务繁忙，请稍后重试。',
    'embedding_timeout':'查询向量服务超时，请重试。',
    'embedding_provider_not_configured':'查询向量服务尚未配置。',
    'passage_index_unavailable':'找不到这份文库的段落索引。',
    'item_unavailable':'条目已移动或删除，请重新打开文库。',
    'index_changing':'Zotero 正在更新索引，请稍后重试。',
    'panel_unavailable':'暂时无法读取 VPS 上的 Zotero 文库。'
  };
  async function request(operation,signal) {
    if (!current()) throw new Error('对话已切换，请重新打开 Zotero。');
    const library=cachedLibrary;
    const cachedOp=['item','list','tags'].includes(operation.op) && library?.revision===frameVersion;
    const cache=cachedOp ? (operation.op==='item' ? library.details : library.pages) : null;
    const cacheKey=operation.op==='item' ? operation.key : JSON.stringify(operation);
    if (cache?.has(cacheKey)) return cache.get(cacheKey);
    const response=await fetch(toolbarEndpoint,{
      method:'POST',credentials:'same-origin',redirect:'error',cache:'no-store',
      mode:'same-origin',referrerPolicy:'same-origin',referrer:'/',
      headers:{'Content-Type':'application/json','X-Requested-With':'RainyZoteroV1'},
      signal:signal || lifetime.signal,body:JSON.stringify(operation)
    });
    const result=await response.json().catch(()=>null);
    if (response.status===403 && result?.detail==='invalid_zotero_request') {
      throw new Error('Zotero 请求未通过校验，请刷新聊天页面后重试。');
    }
    if (!response.ok || !result || !Object.hasOwn(result,'zotero')) {
      throw new Error('无法使用 Zotero，请确认已登录、插件已启用，且有此工作台的访问权限。');
    }
    if (result.error) throw new Error(errors[result.error] || 'Zotero 服务暂时不可用，请稍后重试。');
    if (!current()) throw new Error('对话已切换。');
    if (operation.op==='sync-status' && result.zotero?.state==='done' && library===cachedLibrary) {
      library?.pages.clear();
      library?.details.clear();
    }
    if (cache && library===cachedLibrary && frameVersion===library.revision) {
      if (cache.size>=64) cache.delete(cache.keys().next().value);
      cache.set(cacheKey,result.zotero);
    }
    return result.zotero;
  }

  function cite(text) {
    if (!current() || panel.hidden) throw new Error('请在当前对话重新打开 Zotero 后加入引用。');
    if (typeof text!=='string' || !text.trim()) throw new Error('请选择要引用的条目或段落。');
    const input=composer(), editor=input?.editor;
    if (input instanceof HTMLTextAreaElement && !input.disabled && !input.readOnly) {
      const end=input.value.length;
      input.setRangeText((end ? '\n' : '')+text,end,end,'end');
      input.dispatchEvent(new Event('input',{bubbles:true}));
      if (panel.hasAttribute('data-sheet')) close();
      return;
    }
    if (!editor?.isEditable) throw new Error('聊天输入框尚不可编辑，可以先浏览，稍后再加入引用。');
    const lines=text.split('\n');
    const content=[];
    for (const [n,line] of lines.entries()) {
      if (n) content.push({type:'hardBreak'});
      if (line) content.push({type:'text',text:line});
    }
    const end=editor.state.doc.content.size;
    const at=editor.isEmpty ? {from:0,to:end} : end;
    // Insert plain schema nodes in a single editor transaction, preserving existing marks and attachments.
    if (!editor.commands.insertContentAt(at,{type:'paragraph',content})) throw new Error('未能加入引用。');
    if (panel.hasAttribute('data-sheet')) close();
  }
  frame.rainyZotero={request,cite,close};
  function setTheme() {
    const dark=document.documentElement.classList.contains('dark');
    panel.toggleAttribute('data-dark',dark);
    const root=frame.contentDocument?.documentElement;
    if (root) root.style.colorScheme=dark ? 'dark' : 'light';
  }
  const theme=new MutationObserver(setTheme);
  theme.observe(document.documentElement,{attributes:true,attributeFilter:['class']});
  setTheme();
  frame.addEventListener('load',()=>{
    if (!frame.contentDocument?.documentElement.hasAttribute('data-in-chat')) {
      if (frame.contentDocument?.URL==='about:srcdoc') {
        loading=false;label.textContent='文库界面未能加载。';retry.hidden=false;
      }
      return;
    }
    ready=true;loading=false;status.hidden=true;frame.style.visibility='visible';setTheme();
    if (!panel.hidden) frame.contentDocument.getElementById('scope')?.focus({preventScroll:true});
  });
  async function load() {
    loading=true;retry.hidden=true;frame.style.visibility='hidden';
    label.textContent='正在打开文库…';status.hidden=false;
    try {
      const known=cachedLibrary?.revision;
      const result=await request({op:'library',known});
      if (!current()) return;
      if (!result.unchanged) {
        if (!result.catalog?.live || !result.html || !result.revision) throw new Error('未能读取完整文库。');
        cachedLibrary={revision:result.revision,catalog:result.catalog,html:result.html,canSync:result.can_sync,details:new Map(),pages:new Map()};
      }
      if (!cachedLibrary || result.revision!==cachedLibrary.revision) throw new Error('文库已经更新，请重试。');
      if (ready && frameVersion===result.revision) {
        loading=false;status.hidden=true;frame.style.visibility='visible';
        if (!panel.hidden) frame.contentDocument?.getElementById('scope')?.focus({preventScroll:true});
        return;
      }
      ready=false;frameVersion=result.revision;frame.rainyZotero.catalog=cachedLibrary.catalog;
      frame.rainyZotero.canSync=cachedLibrary.canSync;
      frame.srcdoc=cachedLibrary.html;
    } catch (error) {
      if (!panel.isConnected) return;
      loading=false;label.textContent=error.message;retry.hidden=false;
    }
  }
  retry.onclick=()=>{if (!loading) load();};
  function size(opening=false) {
    const total=chatShell.clientWidth;
    const sheet=window.innerWidth<760 || total<610;
    panel.toggleAttribute('data-sheet',sheet);
    chatShell.toggleAttribute('data-zotero-docked',!sheet && (opening || !panel.hidden));
    const min=320,max=Math.max(min,total-270);
    const width=Math.round(Math.max(min,Math.min(max,preferredWidth ?? Math.min(560,total*.44))));
    panel.style.setProperty('--zotero-width',width+'px');
    rail.setAttribute('aria-valuemin',String(min));rail.setAttribute('aria-valuemax',String(max));
    rail.setAttribute('aria-valuenow',String(width));
  }
  const resize=new ResizeObserver(()=>size());
  resize.observe(chatShell);
  const navigation=new MutationObserver(()=>{
    if (!pane.isConnected || !panel.isConnected || !sameChat()) destroy();
    else if (pane.classList.contains('hidden') && !panel.hidden) close();
  });
  navigation.observe(document.body,{subtree:true,childList:true});
  navigation.observe(pane,{attributes:true,attributeFilter:['class','data-chat-id']});
  window.addEventListener('popstate',()=>{if (location.pathname!==route) destroy();},{signal:lifetime.signal});
  window.addEventListener('pagehide',destroy,{once:true,signal:lifetime.signal});
  const reset=()=>{preferredWidth=null;size();};
  rail.addEventListener('pointerdown',event=>{
    if (event.button!==0 || !event.isPrimary) return;
    drag={id:event.pointerId,x:event.clientX,width:panel.offsetWidth};
    rail.setPointerCapture(event.pointerId);frame.style.pointerEvents='none';
  });
  rail.addEventListener('pointermove',event=>{
    if (drag?.id!==event.pointerId) return;
    preferredWidth=drag.width+drag.x-event.clientX;size();
  });
  for (const type of ['pointercancel','pointerup','lostpointercapture']) rail.addEventListener(type,()=>{
    drag=null;frame.style.pointerEvents='';
  });
  rail.ondblclick=reset;
  rail.onkeydown=event=>{
    const step=event.shiftKey ? 64 : 16;
    if (event.key==='ArrowLeft') preferredWidth=panel.offsetWidth+step;
    else if (event.key==='ArrowRight') preferredWidth=panel.offsetWidth-step;
    else if (event.key==='Home') preferredWidth=320;
    else if (event.key==='End') preferredWidth=Number(rail.getAttribute('aria-valuemax'));
    else if (event.key==='Enter') preferredWidth=null;
    else if (event.key==='Escape') {close();return;}
    else return;
    event.preventDefault();size();
  };
  show();
  return true;
}
