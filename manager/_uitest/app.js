// Affinity 插件管理器 — 前端壳（M2 最小验证）
// 40x40 悬浮钮 <-> 298x418 四页签面板；状态点来自 Rust 侧 backend_status。

const TA = window.__TAURI__;
const invoke = TA.core.invoke;
const win = TA.window.getCurrentWindow();

const $ = (id) => document.getElementById(id);
const orb = $('orb'), panel = $('panel'), dot = $('dot'), statusText = $('statusText'), startBtn = $('startBtn'), connectBtn = $('connectBtn');
let backendState = 'grey';
let daemonAlive = false;
let connecting = false;

let expanded = false;
let busy = false;
let collapsedPos = null;

const ls = (w, h) => ({ type: 'Logical', width: w, height: h });
const ps = (x, y) => ({ type: 'Physical', x: Math.round(x), y: Math.round(y) });

async function expand() {
  if (expanded || busy) return;
  busy = true;
  try {
    const p = await win.outerPosition();
    collapsedPos = { x: p.x, y: p.y };
    const sf = await win.scaleFactor();
    const W = Math.round(298 * sf), H = Math.round(418 * sf);
    let nx = p.x + Math.round(40 * sf) - W;
    let ny = p.y + Math.round(40 * sf) - H;
    try {
      const mon = await win.currentMonitor();
      if (mon) {
        const mx = mon.position.x, my = mon.position.y;
        nx = Math.min(Math.max(nx, mx), mx + mon.size.width - W);
        ny = Math.min(Math.max(ny, my), my + mon.size.height - H);
      }
    } catch (_) {}
    await win.setSize(ls(298, 418));
    await win.setPosition(ps(nx, ny));
    expanded = true;
    document.body.classList.remove('collapsed');
    document.body.classList.add('expanded');
    panel.hidden = false;
    loadPlugins();
  } catch (e) {
    console.error('expand failed', e);
  } finally {
    busy = false;
  }
}

async function collapse() {
  if (!expanded || busy) return;
  busy = true;
  try {
    expanded = false;
    document.body.classList.add('collapsed');
    document.body.classList.remove('expanded');
    panel.hidden = true;
    await win.setSize(ls(40, 40));
    if (collapsedPos) await win.setPosition(ps(collapsedPos.x, collapsedPos.y));
  } catch (e) {
    console.error('collapse failed', e);
  } finally {
    busy = false;
  }
}

/* 悬浮钮：单击展开；按住拖动改位置 */
let down = null;
orb.addEventListener('pointerdown', (e) => {
  if (expanded) return;
  down = { sx: e.screenX, sy: e.screenY, moved: false };
  e.preventDefault();
});
window.addEventListener('pointermove', async (e) => {
  if (!down || down.moved) return;
  if (Math.abs(e.screenX - down.sx) > 4 || Math.abs(e.screenY - down.sy) > 4) {
    down.moved = true;
    try { await win.startDragging(); } catch (_) {}
    try {
      const q = await win.outerPosition();
      await invoke('save_ui_position', { x: Math.round(q.x), y: Math.round(q.y) });
    } catch (_) {}
    down = null;
  }
});
window.addEventListener('pointerup', () => {
  if (!down) return;
  const wasMove = down.moved;
  down = null;
  if (!wasMove) expand();
});
window.addEventListener('keydown', (e) => {
  if (e.key === 'Escape' && expanded) collapse();
});

/* 拖动结束（窗口 Moved）→ 400ms 后存位置 */
let moveTimer = null;
win.onMoved(() => {
  if (expanded) return;
  clearTimeout(moveTimer);
  moveTimer = setTimeout(async () => {
    if (expanded) return;
    try {
      const q = await win.outerPosition();
      await invoke('save_ui_position', { x: Math.round(q.x), y: Math.round(q.y) });
    } catch (_) {}
  }, 400);
}).catch(() => {});

/* 点外收起：窗口失焦 */
win.onFocusChanged(({ payload: focused }) => {
  if (!focused && expanded) setTimeout(() => { if (expanded) collapse(); }, 150);
}).catch(() => {});

/* 页签切换 */
document.querySelectorAll('.tab[data-tab]').forEach((btn) => {
  btn.addEventListener('click', () => {
    document.querySelectorAll('.tab[data-tab]').forEach((b) => b.classList.remove('active'));
    btn.classList.add('active');
    document.querySelectorAll('.pane').forEach((p) => {
      p.classList.toggle('active', p.dataset.pane === btn.dataset.tab);
    });
    if (btn.dataset.tab === 'fx') loadFx();
  });
});
$('menuBtn').addEventListener('click', () => collapse());

/* 后端状态点 */
function setStatus(s) {
  const state = (s && s.state) || 'grey';
  backendState = state;
  dot.className = 'dot ' + state;
  if (state === 'green') {
    statusText.textContent = 'effect-server v' + (s.version || '?') + ' · :' + (s.port || '');
    startBtn.hidden = true;
  } else if (state === 'yellow') {
    statusText.textContent = '后端启动中…';
    startBtn.hidden = true;
  } else {
    statusText.textContent = '后端未运行';
    startBtn.hidden = false;
  }
  paintConnect();
}
async function pollStatus() {
  try { setStatus(await invoke('backend_status')); }
  catch (_) { setStatus({ state: 'grey' }); }
}
function paintConnect() {
  if (connecting) { connectBtn.hidden = false; connectBtn.textContent = '连接中…'; connectBtn.disabled = true; connectBtn.classList.remove('on'); return; }
  if (daemonAlive) { connectBtn.hidden = false; connectBtn.textContent = '已连接'; connectBtn.disabled = true; connectBtn.classList.add('on'); return; }
  connectBtn.hidden = backendState !== 'green';
  connectBtn.textContent = '连接 Affinity';
  connectBtn.disabled = false;
  connectBtn.classList.remove('on');
}
async function pollDaemon() {
  try { const s = await invoke('daemon_status'); daemonAlive = !!(s && s.alive); }
  catch (_) { daemonAlive = false; }
  paintConnect();
}
connectBtn.addEventListener('click', async () => {
  if (connecting) return;
  connecting = true; paintConnect();
  try { const r = await invoke('daemon_connect'); if (r && r.ok) daemonAlive = true; else console.warn('daemon_connect', r); }
  catch (e) { console.error('daemon_connect failed', e); }
  connecting = false;
  await pollDaemon();
});
startBtn.addEventListener('click', async () => {
  startBtn.disabled = true;
  try { await invoke('start_backend'); } catch (e) { console.error(e); }
  startBtn.disabled = false;
  pollStatus();
});

/* 插件列表（/v1/plugins） */
let pluginsData = null;
let pluginsLoading = false;
let togglingId = null;

function el(tag, cls, text) {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (text != null) n.textContent = text;
  return n;
}

/* 仪表式图标：实心块 + 挖孔（非线性图标） */
const ICONS = {
  filter: '<svg viewBox="0 0 24 24" aria-hidden="true"><path fill="#F5EDDC" fill-rule="evenodd" d="M2 3h20v3.4L14.2 14.3V21L9.8 23v-8.7L2 6.4V3Zm10 3.3L8.2 7h7.6L12 6.3Z"/></svg>',
  cutout: '<svg viewBox="0 0 24 24" aria-hidden="true"><path fill="#F5EDDC" fill-rule="evenodd" d="M4 4h12l4 4v12H4V4Zm3 3v2.2h2.2V7H7Zm4.8 0v2.2H14V7h-2.2ZM7 12.8V15h2.2v-2.2H7Zm4.8 0V15H14v-2.2h-2.2ZM7 17v2.2h10V17H7Z"/></svg>',
  'cutout-select': '<svg viewBox="0 0 24 24" aria-hidden="true"><path fill="#F5EDDC" d="M5 2.6 19.5 11l-5.6 1.4L11 18.8 5 2.6Z"/><circle cx="13.8" cy="11.4" r="1.2" fill="#D75831"/></svg>',
  hint: '<svg viewBox="0 0 24 24" aria-hidden="true"><path fill="#F5EDDC" fill-rule="evenodd" d="M2 5h20v14H2V5Zm3 3v2h2V8H5Zm3 0v2h2V8H8Zm3 0v2h2V8h-2Zm3 0v2h2V8h-2Zm4 0v2h2V8h-2ZM5 12v2h2v-2H5Zm3 0v2h8v-2H8Zm9 0v2h2v-2h-2Zm-12 2.6v2h14v-2H5Z"/></svg>',
  bridge: '<svg viewBox="0 0 24 24" aria-hidden="true"><path fill="#F5EDDC" d="M8 2h2v4H8V2Zm6 0h2v4h-2V2ZM5 6h14v5a6 6 0 0 1-5 5.9V21h-4v-4.1A6 6 0 0 1 5 11V6Zm5 2v3h4V8h-4Z"/></svg>',
};
const iconFor = (it) => ICONS[it.kind] || ICONS[it.id] || ICONS.hint;

let currentItems = [];
let detailId = null;
let fxCat = null, modelsMeta = null, detailLoading = false;

function renderPlugins(data) {
  const list = $('pluginList');
  list.textContent = '';
  const items = (data && data.items) || [];
  currentItems = items;
  const count = items.length ? (data.enabled_count != null ? data.enabled_count : '-') + ' / ' + items.length : '';
  $('pluginCount').textContent = count;
  $('pluginCount').title = items.length ? '已启用 ' + count : '';
  if (!items.length) { list.appendChild(el('div', 'dim', '没有插件')); return; }
  for (const it of items) {
    const row = el('div', 'item-row');
    const card = el('button', 'item');
    card.type = 'button';
    card.classList.toggle('is-off', it.available === false || !it.enabled);
    const ic = el('span', 'item-ic');
    ic.innerHTML = iconFor(it);
    card.appendChild(ic);
    card.appendChild(el('span', 'name', it.name || it.id || '?'));
    const stCls = it.available === false ? 'off' : (it.enabled ? 'live' : 'idle');
    const stTxt = it.available === false ? '未就绪' : (it.enabled ? '已启用' : '未启用');
    const st = el('span', 'state ' + stCls);
    st.setAttribute('aria-label', stTxt);
    st.title = stTxt;
    card.appendChild(st);
    const action = it.available === false ? '未就绪' : (it.enabled ? '点击停用' : '点击启用');
    card.title = [it.name || '', it.about || '', stTxt, action, it.version ? 'v' + it.version : ''].filter(Boolean).join(' · ');
    if (it.available === false) card.disabled = true;
    else {
      card.setAttribute('aria-pressed', it.enabled ? 'true' : 'false');
      card.addEventListener('click', () => togglePlugin(it));
    }
    const open = el('button', 'item-open', '›');
    open.type = 'button';
    open.title = '参数与详情';
    open.setAttribute('aria-label', '打开 ' + (it.name || it.id || '') + ' 参数');
    open.addEventListener('click', (ev) => { ev.stopPropagation(); openDetail(it); });
    row.appendChild(card);
    row.appendChild(open);
    list.appendChild(row);
  }
  if (detailId) { const cur = items.find((x) => x.id === detailId); if (cur) renderDetail(cur); else closeDetail(); }
}
async function togglePlugin(it) {
  if (togglingId) return;
  togglingId = it.id;
  try {
    const data = await invoke('set_plugin_enabled', { id: it.id, enabled: !it.enabled });
    pluginsData = data;
    renderPlugins(data);
  } catch (e) { console.error('set_plugin_enabled failed', e); }
  finally { togglingId = null; }
}
async function loadPlugins() {
  if (pluginsLoading) return;
  pluginsLoading = true;
  try {
    const data = await invoke('get_plugins');
    if (JSON.stringify(data) !== JSON.stringify(pluginsData)) { pluginsData = data; renderPlugins(data); }
  } catch (_) { /* 后端未就绪，稍后 pollStatus 再触发 */ }
  finally { pluginsLoading = false; }
}

/* 启动 */

/* 二级面板：参数表单 + 专属面板信息 + 操作 */
function openDetail(it) { detailId = it.id; $('pluginList').hidden = true; renderDetail(it); }
function closeDetail() { detailId = null; const d = $('pluginDetail'); d.hidden = true; d.textContent = ''; $('pluginList').hidden = false; }
function rerenderDetail() { if (detailId) { const cur = currentItems.find((x) => x.id === detailId); if (cur) renderDetail(cur); } }
function getSavedParams(id) { try { return JSON.parse(localStorage.getItem('affinity.params.' + id) || '{}') || {}; } catch (_) { return {}; } }
function saveParam(id, key, value) { const all = getSavedParams(id); all[key] = value; try { localStorage.setItem('affinity.params.' + id, JSON.stringify(all)); } catch (_) {} }
function paramOptions(it, p) {
  let vals = Array.isArray(p.items) ? p.items.slice() : [];
  if (it.kind === 'filter' && p.key === 'filter' && fxCat && Array.isArray(fxCat.styles) && fxCat.styles.length) vals = fxCat.styles.map((s) => s.name);
  if (it.kind === 'cutout' && p.key === 'model' && modelsMeta && Array.isArray(modelsMeta.models)) {
    const on = modelsMeta.models.filter((m) => m.on_disk).map((m) => m.name).sort();
    if (on.length) vals = ['auto'].concat(on.filter((x) => x !== 'auto'));
  }
  return vals;
}
function makeField(it, p) {
  const saved = getSavedParams(it.id);
  const cur = saved[p.key] !== undefined ? saved[p.key] : p.def;
  const f = el('label', 'field');
  f.appendChild(el('span', 'f-label', p.label || p.key));
  if (p.type === 'combo') {
    const sel = document.createElement('select');
    for (const v of paramOptions(it, p)) { const o = document.createElement('option'); o.value = v; o.textContent = v; sel.appendChild(o); }
    if (![...sel.options].some((o) => o.value === cur) && cur !== undefined) { const o = document.createElement('option'); o.value = cur; o.textContent = cur; sel.appendChild(o); }
    sel.value = cur !== undefined ? cur : (sel.options[0] ? sel.options[0].value : '');
    sel.addEventListener('change', () => saveParam(it.id, p.key, sel.value));
    f.appendChild(sel);
  } else if (p.type === 'number') {
    const inp = document.createElement('input'); inp.type = 'number';
    if (p.min != null) inp.min = p.min;
    if (p.max != null) inp.max = p.max;
    if (p.step != null) inp.step = p.step;
    inp.value = cur != null ? cur : '';
    inp.addEventListener('change', () => saveParam(it.id, p.key, Number(inp.value)));
    f.appendChild(inp);
  } else {
    const inp = document.createElement('input'); inp.type = 'text'; inp.value = cur != null ? cur : '';
    inp.addEventListener('change', () => saveParam(it.id, p.key, inp.value));
    f.appendChild(inp);
  }
  return f;
}
const KIND_NAMES = { filter: '滤镜', cutout: '抠图', 'cutout-select': '点选抠图', hint: '快捷键提示', bridge: 'Photoshop 桥' };
function renderDetail(it) {
  const box = $('pluginDetail'); box.hidden = false; box.textContent = '';
  const stCls = it.available === false ? 'off' : (it.enabled ? 'live' : 'idle');
  const stTxt = it.available === false ? '未就绪' : (it.enabled ? '已启用' : '未启用');

  const top = el('div', 'd-top');
  const back = el('button', 'd-back', '‹ 返回'); back.type = 'button'; back.onclick = closeDetail;
  top.appendChild(back);
  const chip = el('span', 'd-chip');
  chip.appendChild(el('i', 'state ' + stCls));
  chip.appendChild(el('span', null, stTxt));
  top.appendChild(chip);
  box.appendChild(top);

  const hero = el('div', 'd-hero');
  const ic = el('span', 'item-ic'); ic.innerHTML = iconFor(it);
  hero.appendChild(ic);
  const ht = el('div', 'd-hero-txt');
  ht.appendChild(el('div', 'd-name', it.name || it.id || '?'));
  if (it.about) ht.appendChild(el('div', 'd-about', it.about));
  hero.appendChild(ht);
  box.appendChild(hero);

  const facts = el('div', 'd-facts');
  const addFact = (k, v) => { const f = el('div', 'd-fact'); f.appendChild(el('span', 'd-fact-k', k)); f.appendChild(el('span', 'd-fact-v', v)); facts.appendChild(f); };
  if (KIND_NAMES[it.kind]) addFact('类型', KIND_NAMES[it.kind]);
  if (it.version) addFact('版本', it.version);
  addFact('标识', it.id || '');
  box.appendChild(facts);

  if (it.available === false) box.appendChild(el('div', 'd-notice', '这个插件还没做出来（未就绪）：现在不能启用，也没有可调参数。'));

  const params = it.params || [];
  if (params.length) {
    const sec = el('div', 'd-sec');
    sec.appendChild(el('div', 'd-sec-title', '参数'));
    for (const p of params) sec.appendChild(makeField(it, p));
    box.appendChild(sec);
  } else {
    box.appendChild(el('div', 'd-empty', '没有可调参数'));
  }
  if (it.kind === 'filter') {
    const n = fxCat && fxCat.styles ? fxCat.styles.length : null;
    box.appendChild(el('div', 'd-note', n != null ? '专属面板：' + n + ' 个风格滤镜（/v1/fx）' : '专属面板：读取 /v1/fx …'));
    if (n == null && !detailLoading) { detailLoading = true; invoke('get_fx_catalogue').then((v) => { fxCat = v; rerenderDetail(); }).catch(() => {}).finally(() => { detailLoading = false; }); }
  }
  if (it.kind === 'cutout') {
    const n = modelsMeta && modelsMeta.models ? modelsMeta.models.filter((m) => m.on_disk).length : null;
    box.appendChild(el('div', 'd-note', n != null ? '专属面板：' + n + ' 个抠图模型在盘（/v1/models）' : '专属面板：读取 /v1/models …'));
    if (n == null && !detailLoading) { detailLoading = true; invoke('get_models_meta').then((v) => { modelsMeta = v; rerenderDetail(); }).catch(() => {}).finally(() => { detailLoading = false; }); }
  }
  if (it.kind === 'bridge') {
    box.appendChild(el('div', 'd-note', '专属面板：.8bf Photoshop 插件（像素 ▸ 滤镜 ▸ 插件 ▸ AffinityPlugin ▸ AffinityBridge）'));
  }
  if (it.available !== false && (it.kind === 'filter' || it.kind === 'cutout')) addAffinityBox(box, it);
  const acts = el('div', 'd-actions');
  const dir = el('button', 'mini', '打开目录'); dir.type = 'button';
  dir.addEventListener('click', async () => { try { await invoke('open_plugin_dir'); } catch (e) { console.error(e); } });
  acts.appendChild(dir);
  if (it.available !== false) {
    const tg = el('button', 'mini', it.enabled ? '停用' : '启用'); tg.type = 'button';
    tg.addEventListener('click', () => togglePlugin(it));
    acts.appendChild(tg);
  }
  const del = el('button', 'mini danger', '卸载'); del.type = 'button';
  del.addEventListener('click', async () => {
    if (!window.confirm('卸载 ' + (it.name || it.id) + '？会删掉 plugins/' + it.id + ' 目录。')) return;
    try { await invoke('uninstall_plugin', { id: it.id }); closeDetail(); pluginsData = null; loadPlugins(); }
    catch (e) { console.error(e); }
  });
  acts.appendChild(del);
  box.appendChild(acts);
}

/* 直连 Affinity（MCP 6767）：面板 → 当前选区 → 新图层，不经 daemon 轮询 */
let affState = null;

function affLine(s) {
  if (!s || s.mcp !== 'up') {
    const why = s && s.hint ? s.hint : 'Affinity 没在运行，或 MCP 端口没开';
    return '未连接 · ' + why;
  }
  const d = (s.documents || [])[0];
  if (!d) return '已连接 · 没有打开的文档';
  const sel = d.selection && d.selection.w
    ? ' · 选区 ' + d.selection.w + '×' + d.selection.h
    : ' · 未选区';
  return '已连接 · ' + (d.title || '文档') + ' · ' + d.w + '×' + d.h + ' · ' + (d.layers || 0) + ' 层' + sel;
}

async function refreshAffBox(node, force) {
  if (!force && affState) { node.textContent = affLine(affState); return; }
  node.textContent = '连接 Affinity …';
  try {
    affState = await invoke('affinity_status');
  } catch (e) {
    affState = { mcp: 'down', hint: '后端未运行' };
  }
  node.textContent = affLine(affState);
}

function getEffectId(it) { try { return localStorage.getItem('affinity.effect.' + it.id) || ''; } catch (_) { return ''; } }
function setEffectId(it, id) {
  try {
    if (id) localStorage.setItem('affinity.effect.' + it.id, id);
    else localStorage.removeItem('affinity.effect.' + it.id);
  } catch (_) {}
}

function collectParams(it) {
  const saved = getSavedParams(it.id);
  const out = {};
  for (const p of (it.params || [])) out[p.key] = saved[p.key] !== undefined ? saved[p.key] : p.def;
  // 界面用 0–100 的百分比，后端吃 0–1
  if (out.intensity !== undefined && Number(out.intensity) > 1) out.intensity = Number(out.intensity) / 100;
  return out;
}

function addAffinityBox(box, it) {
  const sec = el('div', 'd-sec');
  sec.appendChild(el('div', 'd-sec-title', '应用到 Affinity'));
  const line = el('div', 'd-note', '连接 Affinity …');
  sec.appendChild(line);
  const row = el('div', 'd-actions');
  const go = el('button', 'mini primary', '应用到当前选区');
  go.type = 'button';
  go.addEventListener('click', async () => {
    const old = go.textContent;
    go.disabled = true; go.textContent = '处理中…';
    try {
      const plugin = it.kind === 'filter' ? 'fx.filters' : 'cutout.auto';
      const params = collectParams(it);
      const known = getEffectId(it);
      const adjusting = !!known;
      if (adjusting) params.effect_id = known;
      let r = await invoke('affinity_apply', { plugin, params });
      // 记录失效（换了文档/层被删）→ 老实退回落一层
      if (!(r && r.ok) && adjusting) {
        setEffectId(it, '');
        delete params.effect_id;
        r = await invoke('affinity_apply', { plugin, params });
      }
      if (r && r.ok) {
        const eid = r.effect_id || r.id || '';
        if (eid) setEffectId(it, eid);
        line.textContent = (adjusting && r.id ? '已原地更新' : '已落层') +
          ' · ' + r.width + '×' + r.height + ' · ' + r.ms + 'ms（' + (r.filter || '') + '）';
        affState = null;
        refreshAffBox(line, true);
      } else {
        line.textContent = '失败：' + ((r && r.error) || '未知错误');
      }
    } catch (e) {
      line.textContent = '失败：' + (e && e.message ? e.message : e);
    } finally {
      go.disabled = false; go.textContent = old;
    }
  });
  row.appendChild(go);
  const relayer = el('button', 'mini', '重新落一层');
  relayer.type = 'button';
  relayer.title = '扔掉这个插件的调参记录，下一按就新建一层（默认是原地改参数）';
  relayer.addEventListener('click', () => {
    setEffectId(it, '');
    line.textContent = '已解除绑定：下一次点「应用」会新建一层';
  });
  row.appendChild(relayer);
  const re = el('button', 'mini', '刷新连接');
  re.type = 'button';
  re.addEventListener('click', () => { affState = null; refreshAffBox(line, true); });
  row.appendChild(re);
  sec.appendChild(row);
  box.appendChild(sec);
  refreshAffBox(line, false);
}

pollStatus();
pollDaemon();
setInterval(pollStatus, 1500);
setInterval(pollDaemon, 1500);
setInterval(loadPlugins, 3000);

/* 插件页头部：打开目录 / 装 zip */
$('pluginDirBtn').addEventListener('click', async () => { try { await invoke('open_plugin_dir'); } catch (e) { console.error(e); } });
$('installZipBtn').addEventListener('click', () => $('zipFile').click());
$('zipFile').addEventListener('change', async (ev) => {
  const f = ev.target.files && ev.target.files[0]; if (!f) return;
  try {
    const buf = new Uint8Array(await f.arrayBuffer());
    await invoke('install_plugin_zip', { name: f.name, data: Array.from(buf) });
    pluginsData = null; loadPlugins();
  } catch (e) { console.error('install zip failed', e); }
  ev.target.value = '';
});

/* ---------- 滤镜库页（M3.6）：/v1/fx 全量 38 个，点击直落 Affinity 当前文档 ---------- */
let fxCatalogue = null;
let fxLoading = false;
let fxBusyName = null;
const FX_NAMES = {
  contour: '等高线', 'glow-edges': '照亮边缘', glass: '玻璃', 'path-blur': '路径模糊',
  coloredPencil: '彩色铅笔', cutout: '剪贴画', dryBrush: '干画笔', filmGrain: '胶片颗粒',
  fresco: '壁画', neonGlow: '霓虹灯光', oilPaint: '油画', paintDaubs: '绘画涂抹',
  paletteKnife: '调色刀', plasticWrap: '塑料包装', posterEdges: '海报边缘',
  roughPastels: '粗糙蜡笔', smudgeStick: '涂抹棒', sponge: '海绵', underpainting: '底纹效果',
  watercolor: '水彩', spatter: '喷溅',
  accentedEdges: '强化的边缘', angledStrokes: '成角的线条', crosshatch: '阴影线',
  darkStrokes: '深色线条', inkOutlines: '墨水轮廓', sprayedStrokes: '喷色描边', sumiE: '水墨画',
  graphicPen: '绘图笔', halftonePattern: '半调图案',
  craquelure: '龟裂缝', mosaicTiles: '马赛克拼贴', patchwork: '拼缀图',
  stainedGlass: '染色玻璃', texturizer: '纹理化',
  extrude: '凸出', tiles: '拼贴', wind: '风',
};
const FX_ORDER = ['真缺口', '艺术', '笔触', '素描', '纹理', '风格化'];
const fxLabel = (n) => FX_NAMES[n] || n;

async function loadFx(force) {
  if (fxLoading) return;
  if (fxCatalogue && !force) { renderFx(); return; }
  fxLoading = true;
  const host = $('fxList');
  try {
    fxCatalogue = await invoke('get_fx_catalogue');
    renderFx();
  } catch (e) {
    host.textContent = '';
    host.appendChild(el('div', 'dim', '滤镜目录读不到（后端没在跑？）：' + (e && e.message ? e.message : e)));
    $('fxCount').textContent = '';
  } finally { fxLoading = false; }
}

function renderFx() {
  const host = $('fxList'); host.textContent = '';
  const items = (fxCatalogue && fxCatalogue.gallery) || [];
  $('fxCount').textContent = items.length ? items.length + ' 个' : '';
  if (!items.length) { host.appendChild(el('div', 'dim', '目录为空')); return; }
  const byCat = {};
  for (const it of items) (byCat[it.category] = byCat[it.category] || []).push(it);
  const cats = FX_ORDER.filter((c) => byCat[c] && byCat[c].length)
    .concat(Object.keys(byCat).filter((c) => !FX_ORDER.includes(c)));
  for (const cat of cats) {
    host.appendChild(el('div', 'fx-group', cat + ' · ' + byCat[cat].length));
    for (const it of byCat[cat]) {
      const row = el('button', 'fx-row');
      row.type = 'button';
      row.dataset.fx = it.name;
      row.appendChild(el('span', 'fx-name', fxLabel(it.name)));
      row.appendChild(el('span', 'fx-en', it.name));
      row.title = fxLabel(it.name) + '（' + it.name + '）· 点击落到 Affinity 当前文档';
      row.addEventListener('click', () => applyFx(it, row));
      host.appendChild(row);
    }
  }
}

async function applyFx(it, row) {
  if (fxBusyName) return;
  fxBusyName = it.name;
  const st = $('fxStatus');
  document.querySelectorAll('.fx-row.busy').forEach((r) => r.classList.remove('busy'));
  row.classList.add('busy');
  st.className = 'fx-status run';
  st.textContent = '正在应用 ' + fxLabel(it.name) + ' …';
  try {
    const r = await invoke('affinity_apply', { plugin: 'fx.filters', params: { filter: it.name } });
    if (r && (r.ok || r.node_id)) {
      const size = r.width ? r.width + '×' + r.height + ' · ' : '';
      st.className = 'fx-status ok';
      st.textContent = '已落层 · ' + fxLabel(it.name) + ' · ' + size + (r.ms || '?') + 'ms';
    } else {
      st.className = 'fx-status err';
      st.textContent = '失败：' + ((r && r.error) || '未知错误');
    }
  } catch (e) {
    st.className = 'fx-status err';
    st.textContent = '失败：' + (e && e.message ? e.message : e);
  } finally {
    row.classList.remove('busy');
    fxBusyName = null;
  }
}
$('fxRefreshBtn').addEventListener('click', () => loadFx(true));

/* ---------- 设置页（置顶 / 呼出快捷键 / 随 Affinity 启动） ---------- */
const SET_PREFIX = 'affinity.settings.';
function getPref(k, dflt) { try { const v = localStorage.getItem(SET_PREFIX + k); return v == null ? dflt : JSON.parse(v); } catch (_) { return dflt; } }
function setPref(k, v) { try { localStorage.setItem(SET_PREFIX + k, JSON.stringify(v)); } catch (_) {} }

const settingsState = { onTop: getPref('onTop', true), hotkey: false, autostart: false };
const SETTING_GROUPS = [
  { name: '窗口', rows: [
    { key: 'onTop', name: '始终置顶', desc: '面板浮在 Affinity 窗口上面' },
    { key: 'hotkey', name: '呼出快捷键', desc: 'Ctrl + Alt + P　展开 / 收起面板' },
  ]},
  { name: '启动', rows: [
    { key: 'autostart', name: '随 Affinity 启动', desc: '打开 Affinity 时自动启动管理器（借 Photoshop 桥的 .8bf）' },
  ]},
];
function paintSettings() {
  for (const sw of document.querySelectorAll('.set-row .switch')) {
    const on = !!settingsState[sw.dataset.key];
    sw.classList.toggle('on', on);
    sw.setAttribute('aria-checked', on ? 'true' : 'false');
  }
}
async function toggleSetting(key) {
  const next = !settingsState[key];
  try {
    if (key === 'onTop') { await win.setAlwaysOnTop(next); settingsState.onTop = next; setPref('onTop', next); }
    else if (key === 'hotkey') { settingsState.hotkey = !!(await invoke('hotkey_set', { enabled: next })); }
    else if (key === 'autostart') { settingsState.autostart = !!(await invoke('autostart_set', { enabled: next })); }
  } catch (e) { console.error('setting ' + key + ' failed', e); }
  paintSettings();
}
function buildSettings() {
  const host = $('settingsList'); host.textContent = '';
  let n = 0;
  for (const g of SETTING_GROUPS) {
    host.appendChild(el('div', 'set-group', g.name));
    for (const row of g.rows) {
      n++;
      const r = el('div', 'set-row');
      const txt = el('div', 'set-txt');
      txt.appendChild(el('div', 'set-name', row.name));
      txt.appendChild(el('div', 'set-desc', row.desc));
      r.appendChild(txt);
      const sw = el('button', 'switch'); sw.type = 'button'; sw.dataset.key = row.key;
      sw.setAttribute('role', 'switch'); sw.setAttribute('aria-label', row.name);
      sw.addEventListener('click', () => toggleSetting(row.key));
      r.appendChild(sw);
      host.appendChild(r);
    }
  }
  $('settingsMeta').textContent = n + ' 项';
  paintSettings();
}
async function initSettings() {
  try { settingsState.autostart = !!(await invoke('autostart_get')); } catch (_) {}
  try { settingsState.hotkey = !!(await invoke('hotkey_state')); } catch (_) {}
  try { await win.setAlwaysOnTop(settingsState.onTop); } catch (_) {}
  paintSettings();
}
buildSettings();
initSettings();
try {
  TA.event.listen('affinity-hotkey', () => { if (expanded) collapse(); else expand().then(() => win.setFocus().catch(() => {})); });
} catch (_) {}
