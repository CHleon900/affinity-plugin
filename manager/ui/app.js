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
let anchorBR = null; // 展开态右下角锚点（物理像素）：大预览改尺寸时保持右下角不动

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
    anchorBR = { x: p.x + Math.round(40 * sf), y: p.y + Math.round(40 * sf) };
    let nx = anchorBR.x - W;
    let ny = anchorBR.y - H;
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
    if (window.AffShortcuts) window.AffShortcuts.load();
    pollStatus();
    pollDaemon();
    hintIdle();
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
    anchorBR = null;
    hintIdle();
    refreshHint();
    await win.setSize(ls(40, 40));
    if (collapsedPos) await win.setPosition(ps(collapsedPos.x, collapsedPos.y));
  } catch (e) {
    console.error('collapse failed', e);
  } finally {
    busy = false;
  }
}

/* 展开态改尺寸（如 ASCII 大预览）：右下角贴回锚点，不往右侧栏/状态栏溢出 */
async function setPanelSize(w, h) {
  if (!expanded || busy) return;
  busy = true;
  try {
    const sf = await win.scaleFactor();
    const W = Math.round(w * sf), H = Math.round(h * sf);
    let nx = anchorBR ? anchorBR.x - W : 0;
    let ny = anchorBR ? anchorBR.y - H : 0;
    try {
      const mon = await win.currentMonitor();
      if (mon) {
        const mx = mon.position.x, my = mon.position.y;
        nx = Math.min(Math.max(nx, mx), mx + mon.size.width - W);
        ny = Math.min(Math.max(ny, my), my + mon.size.height - H);
      }
    } catch (_) {}
    await win.setSize(ls(w, h));
    await win.setPosition(ps(nx, ny));
  } catch (e) { console.error('setPanelSize failed', e); }
  finally { busy = false; }
}
window.AffPanelSize = { set: setPanelSize };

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
  const tag = ((e.target && e.target.tagName) || '').toLowerCase();
  const typing = tag === 'input' || tag === 'textarea' || tag === 'select';
  if (e.key === 'Escape') {
    if (fxp.it) { fxpCancel(); e.preventDefault(); return; }
    if (window.AffAsc && window.AffAsc.isOpen()) { window.AffAsc.close(); e.preventDefault(); return; }
    if (expanded) { collapse(); return; }
  }
  if (!expanded || e.ctrlKey || e.altKey || e.metaKey) return;
  if (typing) return;
  if (e.key === '1' || e.key === '2' || e.key === '3') {
    switchTab({ 1: 'plugins', 2: 'fx', 3: 'settings' }[e.key]);
    e.preventDefault();
    return;
  }
  if (!document.querySelector('.tab.active[data-tab="fx"]')) return;
  if (e.key === 'ArrowDown' || e.key === 'ArrowUp' || e.key === 'ArrowLeft' || e.key === 'ArrowRight') {
    // 两列样本卡：上下跳一行（±2），左右跳一格（±1）
    const step = e.key === 'ArrowDown' ? 2 : e.key === 'ArrowUp' ? -2 : e.key === 'ArrowRight' ? 1 : -1;
    fxMove(step, e.key === 'ArrowDown' || e.key === 'ArrowUp' ? 2 : 1);
    e.preventDefault();
  } else if (e.key === ' ') {
    fxOpenSelected();
    e.preventDefault();
  } else if (e.key === 'Enter') {
    if (fxp.it) fxpApply(); else fxOpenSelected();
    e.preventDefault();
  }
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
    const fxst = $('fxStatus');
    if (fxst) { fxst.className = 'fx-status'; fxst.textContent = ''; }
    if (btn.dataset.tab === 'fx') loadFx();
    hintIdle();
  });
});
function switchTab(name) {
  const btn = document.querySelector('.tab[data-tab="' + name + '"]');
  if (btn) btn.click();
}
$('menuBtn').addEventListener('click', () => collapse());

/* 后端状态点 */
function setStatus(s) {
  const state = (s && s.state) || 'grey';
  backendState = state;
  dot.className = 'dot ' + state;
  if (state === 'green') {
    statusText.textContent = '已连接';
    statusText.title = 'effect-server v' + (s.version || '?') + ' · 端口 ' + (s.port || '');
    startBtn.hidden = true;
  } else if (state === 'yellow') {
    statusText.textContent = '启动中';
    startBtn.hidden = true;
  } else {
    statusText.textContent = '未运行';
    statusText.title = '';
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
  "fx.gallery": "<svg viewBox=\"0 0 100 100\" aria-hidden=\"true\"><path fill=\"currentColor\" fill-rule=\"evenodd\" d=\"M50 2a48 48 0 1 0 0 96a48 48 0 1 0 0-96Z M20 22h60v56H20V22Z M32 34h36v32H32V34Z\"/></svg>",
  filter: "<svg viewBox=\"0 0 100 100\" aria-hidden=\"true\"><path fill=\"currentColor\" fill-rule=\"evenodd\" d=\"M50 2a48 48 0 1 0 0 96a48 48 0 1 0 0-96Z M20 22h60v14L62 62v16l-24 5V62L20 36Z\"/></svg>",
  cutout: "<svg viewBox=\"0 0 100 100\" aria-hidden=\"true\"><path fill=\"currentColor\" fill-rule=\"evenodd\" d=\"M50 2a48 48 0 1 0 0 96a48 48 0 1 0 0-96Z M34 16h12v38h38v12H34V16Z M66 84H54V46H16V34h50v50Z\"/></svg>",
  "cutout-select": "<svg viewBox=\"0 0 100 100\" aria-hidden=\"true\"><path fill=\"currentColor\" fill-rule=\"evenodd\" d=\"M50 2a48 48 0 1 0 0 96a48 48 0 1 0 0-96Z M28 28h44v44H28V28Z M38 38h24v24H38V38Z\"/></svg>",
  hint: "<svg viewBox=\"0 0 100 100\" aria-hidden=\"true\"><path fill=\"currentColor\" fill-rule=\"evenodd\" d=\"M50 2a48 48 0 1 0 0 96a48 48 0 1 0 0-96Z M18 30h64v40H18V30Z M26 38h10v8H26v-8Z M40 38h10v8H40v-8Z M54 38h10v8H54v-8Z M68 38h6v8h-6v-8Z M26 52h48v8H26v-8Z\"/></svg>",
  bridge: "<svg viewBox=\"0 0 100 100\" aria-hidden=\"true\"><path fill=\"currentColor\" fill-rule=\"evenodd\" d=\"M50 2a48 48 0 1 0 0 96a48 48 0 1 0 0-96Z M24 34h22v32H24V34Z M54 34h22v32H54V34Z\"/></svg>",
};
const EN_TAG = { filter: 'Filter stack', cutout: 'Cutout engine', 'cutout-select': 'Cutout select', hint: 'Key hints', bridge: 'Pixel bridge', 'fx.gallery': 'Filter library', 'fx.filters': 'Filter stack', 'ps.bridge': 'Pixel bridge' };
const iconFor = (it) => ICONS[it.kind] || ICONS[it.id] || ICONS.filter;

let currentItems = [];
let detailId = null;
let fxCat = null, modelsMeta = null, detailLoading = false;

function renderPlugins(data) {
  const list = $('pluginList');
  list.textContent = '';
  const items = (data && data.items) || [];
  currentItems = items;
  $('pluginCount').textContent = '';
  if (!items.length) { list.appendChild(el('div', 'dim', '没有插件')); return; }
  for (const it of items) {
    // 一块「模块牌」：左边大图标 + 名称/类型，右边是真正的开关；点牌面看详情。
    const plate = el('div', 'plate');
    plate.classList.toggle('is-off', it.available === false || !it.enabled);
    const main = el('button', 'plate-main');
    main.type = 'button';
    const ic = el('span', 'plate-ic');
    ic.innerHTML = iconFor(it);
    main.appendChild(ic);
    const txt = el('span', 'plate-txt');
    txt.appendChild(el('span', 'plate-name', it.name || it.id || '?'));
    const sub = KIND_NAMES[it.kind] || '';
    if (sub && sub !== String(it.name || '').trim()) txt.appendChild(el('span', 'plate-sub', sub));
    main.appendChild(txt);
    plate.appendChild(el('span', 'plate-mark', (it.id || '').toUpperCase() + (it.version ? ' · ' + it.version : '')));
    plate.appendChild(el('span', 'plate-en', EN_TAG[it.id] || EN_TAG[it.kind] || (it.id || '').toUpperCase()));
    main.title = [it.name || '', it.about || ''].filter(Boolean).join(' · ');
    main.setAttribute('aria-label', '打开 ' + (it.name || it.id || '') + ' 详情');
    main.addEventListener('click', () => openDetail(it));
    plate.appendChild(main);
    if (it.available === false) {
      plate.appendChild(el('span', 'plate-state', '未就绪'));
    } else {
      const sw = el('button', 'switch');
      sw.type = 'button';
      sw.classList.toggle('on', !!it.enabled);
      sw.setAttribute('role', 'switch');
      sw.setAttribute('aria-checked', it.enabled ? 'true' : 'false');
      sw.setAttribute('aria-label', (it.enabled ? '停用 ' : '启用 ') + (it.name || it.id || ''));
      sw.title = it.enabled ? '停用' : '启用';
      sw.addEventListener('click', (ev) => { ev.stopPropagation(); togglePlugin(it); });
      plate.appendChild(sw);
    }
    list.appendChild(plate);
  }
  // 虚线空位：点开选包（也能直接把 .affpkg 拖进面板）
  const add = el('button', 'plate-add');
  add.type = 'button';
  add.title = '安装插件包（.affpkg / .zip）';
  add.setAttribute('aria-label', '安装插件包');
  add.innerHTML = '<svg width="13" height="13" viewBox="0 0 16 16" aria-hidden="true"><path d="M8 3.2v9.6M3.2 8h9.6" fill="none" stroke="currentColor" stroke-width="1.3"/></svg>';
  add.appendChild(el('span', 'plate-add-t', '插件包'));
  add.addEventListener('click', () => $('installZipBtn').click());
  list.appendChild(add);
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
  const dName = String(it.name || it.id || '?').trim();
  const dAbout = String(it.about || '').trim();
  ht.appendChild(el('div', 'd-name', dName));
  if (dAbout && dAbout !== dName) ht.appendChild(el('div', 'd-about', dAbout));
  hero.appendChild(ht);
  box.appendChild(hero);

  const facts = el('div', 'd-facts');
  const addFact = (k, v) => { const f = el('div', 'd-fact'); f.appendChild(el('span', 'd-fact-k', k)); f.appendChild(el('span', 'd-fact-v', v)); facts.appendChild(f); };
  if (KIND_NAMES[it.kind]) addFact('类型', KIND_NAMES[it.kind]);
  if (it.version) addFact('版本', it.version);
  addFact('标识', it.id || '');
  box.appendChild(facts);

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
    const go = el('button', 'd-go');
    go.type = 'button';
    go.innerHTML = '<span>滤镜库</span><span class="d-go-n">' + (n != null ? n + ' 个' : '…') + '</span>';
    go.title = '打开滤镜库';
    go.addEventListener('click', () => switchTab('fx'));
    box.appendChild(go);
    if (n == null && !detailLoading) { detailLoading = true; invoke('get_fx_catalogue').then((v) => { fxCat = v; rerenderDetail(); }).catch(() => {}).finally(() => { detailLoading = false; }); }
  }
  if (it.kind === 'cutout') {
    const n = modelsMeta && modelsMeta.models ? modelsMeta.models.filter((m) => m.on_disk).length : null;
    box.appendChild(el('div', 'd-note', n != null ? n + ' 个模型在盘' : '读取模型…'));
    if (n == null && !detailLoading) { detailLoading = true; invoke('get_models_meta').then((v) => { modelsMeta = v; rerenderDetail(); }).catch(() => {}).finally(() => { detailLoading = false; }); }
  }
  if (it.kind === 'bridge') {
    box.appendChild(el('div', 'd-note', '像素 › 滤镜 › 插件 › AffinityPlugin › AffinityBridge'));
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
  box.appendChild(el('div', 'sheet-scale'));
  const dFoot = el('div', 'd-foot');
  dFoot.appendChild(el('span', 'd-foot-k', '图签'));
  dFoot.appendChild(el('span', 'd-foot-v', (it.id || '').toUpperCase() + ' · ' + (it.version || '—')));
  box.appendChild(dFoot);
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

const panelOpen = () => !document.body.classList.contains('collapsed');
// 收成小球时别按展开态的节奏轮询：以前两个 1.5s 定时器不管窗口是不是收起都照打后端，
// 一次轮询就是三条 HTTP + 后端三行访问日志（日志大头就是它）。展开态保持 1.5s，
// 收起态降到 6s（球上的连接状态还要靠它染色，不能彻底停）。
pollStatus();
pollDaemon();
setInterval(() => { if (panelOpen()) { pollStatus(); pollDaemon(); } }, 1500);
setInterval(() => { if (!panelOpen()) { pollStatus(); pollDaemon(); } }, 6000);
setInterval(() => { if (panelOpen()) loadPlugins(); }, 3000);

/* 插件页头部：打开目录 / 装 zip */
$('pluginDirBtn').addEventListener('click', async () => { try { await invoke('open_plugin_dir'); } catch (e) { console.error(e); } });
$('installZipBtn').addEventListener('click', () => $('zipFile').click());
$('zipFile').addEventListener('change', async (ev) => {
  const f = ev.target.files && ev.target.files[0]; if (!f) return;
  try {
    const buf = new Uint8Array(await f.arrayBuffer());
    await invoke('install_plugin_zip', { name: f.name, data: Array.from(buf) });
    pluginsData = null; loadPlugins();
  } catch (e) { console.error('install zip failed', e); dropMsg('安装失败：' + shortErr(e), true); }
  ev.target.value = '';
});

/* ---------- 拖入安装：把 .affpkg 拖进面板 = 装好 ---------- */
const dropZone = $('dropZone'), dropToast = $('dropToast');
let dropToastTimer = 0;
function dropMsg(msg, isErr) {
  if (!dropToast) return;
  dropToast.className = isErr ? 'err' : '';
  dropToast.textContent = msg;
  dropToast.hidden = false;
  clearTimeout(dropToastTimer);
  dropToastTimer = setTimeout(() => { dropToast.hidden = true; }, 4200);
}
async function installDropped(paths) {
  const packs = (paths || []).filter((p) => /\.(affpkg|zip)$/i.test(p));
  if (!packs.length) { dropMsg('只认 .affpkg / .zip 插件包', true); return; }
  const done = [], failed = [];
  for (const p of packs) {
    try {
      const r = await invoke('install_plugin_pack', { path: p });
      done.push((r && r.name) || p.split(/[\\/]/).pop());
    } catch (e) {
      failed.push(p.split(/[\\/]/).pop() + '：' + shortErr(e));
    }
  }
  pluginsData = null;
  loadPlugins();
  // 滤镜库是按需要才读的：装完要把缓存打掉，切过去才看得见新滤镜
  fxCatalogue = null;
  if (activeTab() === 'fx') loadFx(true);
  if (failed.length) dropMsg('装好了 ' + done.length + ' 个；失败：' + failed.join('；'), true);
  else dropMsg('已安装：' + done.join('、'));
}
if (TA.webview && TA.webview.getCurrentWebview) {
  try {
    const wv = TA.webview.getCurrentWebview();
    if (wv && wv.onDragDropEvent) {
      wv.onDragDropEvent((ev) => {
        const t = ev && ev.payload && ev.payload.type;
        if (t === 'over') {
          if (!expanded) expand();
          dropZone.hidden = false;
        } else if (t === 'leave') {
          dropZone.hidden = true;
        } else if (t === 'drop') {
          dropZone.hidden = true;
          installDropped((ev.payload && ev.payload.paths) || []);
        }
      });
    }
  } catch (e) { console.error('drag-drop unavailable', e); }
}


/* ---------- 滤镜库页（M3.6）：/v1/fx 全量 38 个，点击直落 Affinity 当前文档 ---------- */
let fxCatalogue = null;
let fxPresets = [];
let nfFilters = [];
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
  gaussianBlur: '高斯模糊', desaturate: '去饱和', frostedGlass: '磨砂玻璃', stripedGlass: '条纹玻璃',
  neonLineart: '霓虹线稿',
};
const FX_ORDER = ['基础', '艺术', '笔触', '素描', '纹理', '风格化'];
const FX_GROUP_OLD = { '真缺口': '基础' };   // 旧目录里还写着旧分组名时也归到「基础」，不改后端也能正常显示
const fxLabel = (n) => FX_NAMES[n] || n;
// 标题：后端的 label 是英文 key，中文优先；没有中文时退回 label/name
const fxTitle = (it) => {
  const zh = FX_NAMES[it.name];
  if (zh) return zh;
  return it.label || it.name || "";
};

async function loadFx(force) {
  if (fxLoading) return;
  if (fxCatalogue && !force) { renderFx(); return; }
  fxLoading = true;
  const host = $('fxList');
  try {
    fxCatalogue = await invoke('get_fx_catalogue');
    try { fxPresets = (await invoke('get_presets')).presets || []; } catch (_) { fxPresets = []; }
    try { nfFilters = (await invoke('native_filters')).filters || []; } catch (_) { nfFilters = []; }
    renderFx();
  } catch (e) {
    host.textContent = '';
    host.appendChild(el('div', 'dim', '滤镜目录读不到（后端没在跑？）：' + (e && e.message ? e.message : e)));
    $('fxCount').textContent = '';
  } finally { fxLoading = false; }
}

function fxGroupSel() { try { return localStorage.getItem('affinity.fxgroup') || ''; } catch (_) { return ''; } }
function setFxGroupSel(v) { try { localStorage.setItem('affinity.fxgroup', v); } catch (_) {} }

function fxThumbTag(p) {
  const thumb = el('img', 'fx-thumb');
  thumb.alt = '';
  thumb.decoding = 'async';
  thumb.addEventListener('error', () => thumb.remove());
  invoke('preset_thumb', { id: p.id, size: 192 }).then((src) => { if (src) thumb.src = src; }).catch(() => thumb.remove());
  return thumb;
}

function renderFx() {
  const host = $('fxList'); host.textContent = '';
  const items = (fxCatalogue && fxCatalogue.gallery) || [];
  $('fxCount').textContent = items.length ? items.length + ' 个' : '';
  if (!items.length) { host.appendChild(el('div', 'dim', '目录为空')); return; }
  const byCat = {};
  for (const it of items) {
    const cat = FX_GROUP_OLD[it.category] || it.category;
    (byCat[cat] = byCat[cat] || []).push(it);
  }
  const cats = FX_ORDER.filter((c) => byCat[c] && byCat[c].length)
    .concat(Object.keys(byCat).filter((c) => !FX_ORDER.includes(c)));
  const groups = [];
  if (fxPresets.length) groups.push({ key: '预设', n: fxPresets.length });
  if (nfFilters.length) groups.push({ key: '活滤镜', n: nfFilters.length });
  groups.push({ key: '独立插件', n: 1 });
  for (const cat of cats) groups.push({ key: cat, n: byCat[cat].length });
  let sel = fxGroupSel();
  if (!groups.some((g) => g.key === sel)) sel = groups[0].key;

  // 顶部一组「分组拨片」：只给当前这一组出样本卡，不再把 38 条排成一张长表。
  const rail = el('div', 'fx-rail');
  rail.setAttribute('role', 'tablist');
  for (const g of groups) {
    const chip = el('button', 'fx-chip');
    chip.type = 'button';
    chip.setAttribute('role', 'tab');
    chip.setAttribute('aria-selected', g.key === sel ? 'true' : 'false');
    chip.classList.toggle('on', g.key === sel);
    chip.appendChild(el('span', null, g.key));
    chip.appendChild(el('span', 'fx-chip-n', String(g.n)));
    chip.addEventListener('click', () => { setFxGroupSel(g.key); renderFx(); });
    rail.appendChild(chip);
  }
  host.appendChild(rail);

  const grid = el('div', 'fx-grid');
  grid.setAttribute('role', 'tabpanel');
  if (sel === '预设') {
    for (const p of fxPresets) {
      const tile = el('button', 'fx-tile has-thumb');
      tile.type = 'button';
      tile.dataset.preset = p.id;
      tile.appendChild(fxThumbTag(p));
      tile.appendChild(el('span', 'fx-tile-t', p.name));
      const stepsTxt = (p.steps || []).map(fxLabel).join(' › ');
      if (stepsTxt && stepsTxt !== p.name) tile.appendChild(el('span', 'fx-tile-e', stepsTxt));
      tile.title = p.name + ' · ' + (p.note || '') + '\n来源：' + (p.source || '')
        + (p.builtin === false ? '\n（自己存的预设，点 × 可删）' : '');
      tile.addEventListener('click', () => fxpOpen({
        preset: p.id, name: p.id, label: p.name, steps: p.steps || [],
        params: p.params || [], scaled: p.scaled, builtin: p.builtin,
      }));
      if (p.builtin === false) {
        const del = el('span', 'fx-tile-x', '×');
        del.title = '删掉这条预设';
        del.addEventListener('click', async (ev) => {
          ev.stopPropagation();
          try {
            await invoke('preset_delete', { id: p.id });
            fxPresets = (await invoke('get_presets')).presets || [];
            renderFx();
            const st = $('fxStatus');
            st.className = 'fx-status ok';
            st.textContent = '已删除预设「' + p.name + '」';
          } catch (e) {
            const st = $('fxStatus');
            st.className = 'fx-status err';
            st.textContent = '删不掉：' + shortErr(e);
          }
        });
        tile.appendChild(del);
      }
      grid.appendChild(tile);
    }
  } else if (sel === '活滤镜') {
    for (const f of nfFilters) {
      const tile = el('button', 'fx-tile');
      tile.type = 'button';
      tile.dataset.native = f.key;
      tile.appendChild(el('span', 'fx-tile-t', f.name));
      if (f.group || f.key) tile.appendChild(el('span', 'fx-tile-e', f.group || f.key));
      tile.title = f.name + '（' + f.key + '）· 原生滤镜，画面由 Affinity 实时算，参数可调';
      tile.addEventListener('click', () => nxpOpen(f));
      grid.appendChild(tile);
    }
  } else if (sel === '独立插件') {
    const tile = el('button', 'fx-tile');
    tile.type = 'button';
    tile.dataset.plugin = 'ascii.studio';
    tile.appendChild(el('span', 'fx-tile-t', 'ASCII 矢量生成器'));
    tile.appendChild(el('span', 'fx-tile-e', '独立插件 · 5 种模式 · 可编辑矢量'));
    tile.title = '独立插件 ascii.studio · 不并入像素滤镜链，生成可编辑矢量分组';
    tile.addEventListener('click', () => window.AffAsc && window.AffAsc.open());
    grid.appendChild(tile);
  } else {
    for (const it of byCat[sel]) {
      const tile = el('button', 'fx-tile');
      tile.type = 'button';
      tile.dataset.fx = it.name;
      tile.appendChild(el('span', 'fx-tile-t', fxLabel(it.name)));
      tile.appendChild(el('span', 'fx-tile-e', it.name));
      if (it.gadget) tile.appendChild(el('span', 'fx-tile-mark', String(it.gadget).toUpperCase()));
      tile.title = fxLabel(it.name) + '（' + it.name + '）· 点击先看预览，确认后再落层';
      tile.addEventListener('click', () => fxpOpen(it));
      grid.appendChild(tile);
    }
  }
  host.appendChild(grid);
}

/* ---------- 两段式：点一行 = 先出预览（不碰文档），调好它自己的参数点「应用」才落层 ---------- */
const fxp = { it: null, preset: "", srcKey: "", srcId: "", base: [], vals: {}, ov: {}, seq: 0, timer: 0, applying: false, native: false };

/* 叠加链：选中的这一层已经是效果层时，后端会把已有的链回传（base），
   面板把这条链画成一行 chips —— 新滤镜就接在它后面，点 chip 上的 × 摘掉某一步。 */
function fxpRenderChain() {
  const box = $("fxpChain");
  box.innerHTML = "";
  const base = fxp.base || [];
  box.hidden = base.length === 0;
  if (!base.length) return;
  base.forEach((name, i) => {
    const chip = document.createElement("button");
    chip.type = "button";
    chip.className = "fxp-chip";
    chip.title = "第 " + (i + 1) + " 步：" + name + " · 点击摘掉这一步";
    chip.appendChild(document.createTextNode(fxLabel(name)));
    const x = el("span", "fxp-chip-x", "×");
    chip.appendChild(x);
    chip.addEventListener("click", () => fxChainRemove(i));
    box.appendChild(chip);
    if (i < base.length - 1) box.appendChild(el("span", "fxp-chip-sep", "›"));
  });
}

async function fxChainRemove(i) {
  if (!fxp.srcId) return;
  const hint = $("fxpHint");
  hint.hidden = false;
  hint.textContent = "摘掉这一步…";
  try {
    const r = await invoke("affinity_chain_remove", { id: fxp.srcId, index: i });
    if (r && r.steps) { fxp.base = r.steps; fxpRenderChain(); }
    const st = $("fxStatus");
    st.className = "fx-status ok";
    st.textContent = "已摘掉一步 · 现在 " + (r && r.stacked) + " 个：" + ((r && r.filter) || "");
    fxpRun();
  } catch (e) {
    hint.hidden = false;
    hint.textContent = "摘不掉：" + shortErr(e);
  }
}

function fxpFmt(v, step) {
  const s = Number(step) || 1;
  if (s >= 1) return String(Math.round(v));
  return Number(v).toFixed(s >= 0.1 ? 1 : 2).replace(/0+$/, "").replace(/\.$/, "");
}

function fxpSpec() {
  const out = {};
  for (const k of Object.keys(fxp.vals)) out[k] = fxp.vals[k];
  return out;
}

/* 预设调过的值：{"0": {...}, "1": {...}}，按步骤序号回给后端（内置预设仍按 1500px 口径缩放） */
function fxpOv() {
  const out = {};
  for (const k of Object.keys(fxp.ov || {})) {
    const patch = fxp.ov[k];
    if (patch && Object.keys(patch).length) out[k] = patch;
  }
  return out;
}

/* 预设里那些参数的中文名：预设走的是各滤镜自己的参数名，这里给一套可读标签 */
const PKEY_LABEL = {
  blur: "模糊", jitter: "抖动", grain: "颗粒量", seed: "随机种子", amount: "强度",
  radius: "半径", distance: "距离", curve: "弯曲", angle: "角度",
  period: "条纹宽度", amp: "位移幅度", pre: "预模糊", lens: "横向散焦",
  highlight: "高光", soft: "柔化", hue: "色相", smooth: "平滑",
  threshold: "阈值", gain: "增益", glow: "光晕", base: "底色", levels: "色阶数",
  width: "线宽", cell: "格子", size: "尺寸", strength: "强度", spacing: "间距",
};
/* 预设参数没有写在 fx_params 里（那套只管滤镜库条目的滑杆），所以范围按参数名给启发式：
   0-1 类的给 0..1（值大就给两倍），像素类给 0..3 倍，色相 0..360 —— 允许直接键入任意值。 */
function presetRange(key, v) {
  const n = Number(v) || 0;
  if (/hue/i.test(key)) return { min: 0, max: 360, step: 1 };
  if (/^seed$/i.test(key)) return { min: 1, max: 999, step: 1 };
  if (/^(levels|level)$/i.test(key)) return { min: 2, max: 12, step: 1 };
  if (/^(threshold|amount|grain|curve|highlight|base|strength|soft)$/i.test(key)) {
    return { min: 0, max: Math.max(1, Math.ceil(n * 2 * 10) / 10), step: 0.01 };
  }
  if (/^gain$/i.test(key)) return { min: 0, max: Math.max(5, Math.ceil(n * 2)), step: 0.05 };
  if (/^glow$/i.test(key)) return { min: 0, max: Math.max(20, Math.ceil(n * 2)), step: 0.5 };
  if (/^angle$/i.test(key)) return { min: -180, max: 180, step: 1 };
  return { min: 0, max: Math.max(20, Math.ceil(n * 3)), step: n >= 10 ? 1 : 0.1 };
}

/* 一行参数：数字框 + 滑杆，两个方向同步（数字框允许直接键入，后端不钳制范围）。 */
function fxpParamRow(key, v, rng, onChange) {
  const row = el("div", "np-row");
  row.appendChild(el("span", "np-name", PKEY_LABEL[key] || key));
  const num = document.createElement("input");
  num.type = "number";
  num.className = "np-num";
  num.min = String(rng.min); num.max = String(rng.max); num.step = String(rng.step);
  num.value = String(v);
  const inp = document.createElement("input");
  inp.type = "range";
  inp.className = "np-range";
  inp.min = String(rng.min); inp.max = String(rng.max); inp.step = String(rng.step);
  inp.value = String(v);
  const push = (val, from) => {
    const nv = Number(val);
    if (!isFinite(nv)) return;
    if (from !== "num") num.value = String(nv);
    if (from !== "range") inp.value = String(nv);
    onChange(nv);
    fxpSchedule(160);
  };
  const paint = () => { const sp = inp.max - inp.min; const pct = sp > 0 ? ((Number(inp.value) - inp.min) / sp) * 100 : 0; inp.style.setProperty("--p", pct.toFixed(1) + "%"); };
  inp.addEventListener("input", () => { push(inp.value, "range"); paint(); });
  num.addEventListener("input", () => { push(num.value, "num"); paint(); });
  paint();
  row.appendChild(num);
  row.appendChild(inp);
  return row;
}

function fxpBuildParams(it) {
  const box = $("fxpParams");
  box.innerHTML = "";
  fxp.vals = {};
  fxp.ov = {};
  if (it.preset) {
    // 预设 = 一串步骤：每步露它自己的参数，改完立即重出预览，应用时带着改后的值
    const steps = (it.params || []).filter((s) => s && s.filter);
    if (!steps.length) { box.hidden = true; return; }
    box.hidden = false;
    steps.forEach((st, i) => {
      if (steps.length > 1) box.appendChild(el("div", "np-step", (i + 1) + " · " + fxLabel(st.filter)));
      fxp.ov[i] = {};
      for (const key of Object.keys(st)) {
        if (key === "filter" || typeof st[key] !== "number") continue;
        const v = Number(st[key]);
        fxp.ov[i][key] = v;
        box.appendChild(fxpParamRow(key, v, presetRange(key, v), (nv) => { fxp.ov[i][key] = nv; }));
      }
    });
    if (it.scaled !== false) box.appendChild(el("div", "np-tip", "像素类参数按 1500px 宽标定，落层时随原图等比缩放"));
    return;
  }
  const list = (it.params || []).slice(0, 4);
  if (!list.length) { box.hidden = true; return; }
  box.hidden = false;
  for (const p of list) {
    fxp.vals[p.key] = Number(p.default);
    const row = document.createElement("div");
    row.className = "np-row";
    const name = document.createElement("span");
    name.className = "np-name";
    name.textContent = p.label || p.key;
    const val = document.createElement("span");
    val.className = "np-val";
    val.textContent = fxpFmt(p.default, p.step);
    const inp = document.createElement("input");
    inp.type = "range";
    inp.className = "np-range";
    inp.min = String(p.min);
    inp.max = String(p.max);
    inp.step = String(p.step);
    inp.value = String(p.default);
    inp.dataset.key = p.key;
    if (p.desc) name.title = p.desc;
    const paintN = () => { const sp = p.max - p.min; const pct = sp > 0 ? ((Number(inp.value) - p.min) / sp) * 100 : 0; inp.style.setProperty("--p", pct.toFixed(1) + "%"); };
    inp.addEventListener("input", () => {
      const v = Number(inp.value);
      fxp.vals[p.key] = v;
      val.textContent = fxpFmt(v, p.step);
      paintN();
      fxpSchedule(140);
    });
    paintN();
    row.appendChild(name);
    row.appendChild(val);
    row.appendChild(inp);
    box.appendChild(row);
  }
}

function fxpOpen(it) {
  fxp.it = it;
  fxp.native = false;
  const shot0 = $("fxpImg").parentElement;
  if (shot0) shot0.hidden = false;
  $("fxpImg").hidden = false;
  $("fxpApply").textContent = "应用";
  const nrow0 = $("fxpNativeRow");
  if (nrow0) nrow0.hidden = true;
  fxp.preset = it.preset || "";
  fxp.srcKey = "";
  fxp.srcId = "";
  fxp.base = [];
  fxpRenderChain();
  fxp.seq++;
  clearTimeout(fxp.timer);
  $("fxpName").textContent = fxTitle(it);
  $("fxpMeta").textContent = fxp.preset ? (it.steps || []).map(fxLabel).join(' › ') : "";
  $("fxpImg").removeAttribute("src");
  $("fxpHint").hidden = false;
  $("fxpHint").textContent = "无选区";
  fxpBuildParams(it);
  $("fxPreview").hidden = false;
  const pane = $("fxPreview").parentElement;
  if (pane) pane.classList.add("previewing");
  document.querySelectorAll(".fx-row.sel").forEach((r) => r.classList.remove("sel"));
  const row = fxp.preset
    ? document.querySelector('.fx-row[data-preset="' + it.preset + '"]')
    : document.querySelector('.fx-row[data-fx="' + it.name + '"]');
  if (row) {
    row.classList.add("sel");
    if (row.scrollIntoView) row.scrollIntoView({ block: "nearest" });
  }
  const saveRow = $("fxpSaveRow");
  if (saveRow) { saveRow.hidden = !!fxp.preset; const nm = $("fxpSaveName"); if (nm) nm.value = ""; }
  setPanelHint(fxTitle(it), fxp.preset
    ? ["滑杆=改参数", "回车=应用"]
    : ["滑杆=调参", "回车=应用"]);
  fxpRun();
}


/* ---------- 活滤镜（A 类）：Affinity 原生滤镜节点，画面由宿主实时算，面板只管参数 ---------- */
function nxpBuildParams(it) {
  const box = $("fxpParams");
  box.innerHTML = "";
  const pre = Object.assign({}, fxp.vals || {});
  fxp.vals = {};
  const list = it.params || [];
  if (!list.length) { box.hidden = true; return; }
  box.hidden = false;
  for (const p of list) {
    const row = document.createElement("div");
    row.className = "np-row";
    const name = document.createElement("span");
    name.className = "np-name";
    name.textContent = p.name || p.key;
    name.title = p.key;
    row.appendChild(name);
    if (p.type === "enum") {
      const sel = document.createElement("select");
      sel.className = "np-select";
      for (const opt of (p.options || [])) {
        const o = document.createElement("option");
        o.value = String(opt[0]);
        o.textContent = String(opt[1]);
        sel.appendChild(o);
      }
      const cur = (p.key in pre) ? pre[p.key] : p.default;
      sel.value = String(cur);
      fxp.vals[p.key] = Number(cur);
      sel.addEventListener("change", () => { fxp.vals[p.key] = Number(sel.value); });
      row.appendChild(sel);
    } else if (p.type === "bool") {
      const cb = document.createElement("input");
      cb.type = "checkbox";
      cb.className = "np-check";
      const curb = (p.key in pre) ? pre[p.key] : p.default;
      cb.checked = !!curb;
      fxp.vals[p.key] = !!curb;
      cb.addEventListener("change", () => { fxp.vals[p.key] = cb.checked; });
      row.appendChild(cb);
    } else {
      const step = Number(p.step) || 0.01;
      const curv = (p.key in pre) ? pre[p.key] : p.default;
      const val = document.createElement("span");
      val.className = "np-val";
      val.textContent = fxpFmt(curv, step);
      fxp.vals[p.key] = Number(curv);
      const inp = document.createElement("input");
      inp.type = "range";
      inp.className = "np-range";
      inp.min = String(p.min);
      inp.max = String(p.max);
      inp.step = String(step);
      inp.value = String(curv);
      inp.addEventListener("input", () => {
        const v = Number(inp.value);
        fxp.vals[p.key] = v;
        val.textContent = fxpFmt(v, step);
      });
      row.appendChild(val);
      row.appendChild(inp);
    }
    box.appendChild(row);
  }
  box.appendChild(el("div", "np-tip", "参数在 Affinity 里实时重算；挂上之后还能用「改这一层」继续调"));
}

function nxpOpen(it) {
  fxp.it = it;
  fxp.native = true;
  fxp.preset = "";
  fxp.srcKey = "";
  fxp.srcId = "";
  fxp.base = [];
  fxpRenderChain();
  clearTimeout(fxp.timer);
  $("fxpName").textContent = it.name;
  $("fxpMeta").textContent = (it.group || "") + " · " + it.key;
  const shot = $("fxpImg").parentElement;
  if (shot) shot.hidden = true;
  $("fxpHint").hidden = true;
  const saveRow = $("fxpSaveRow");
  if (saveRow) saveRow.hidden = true;
  fxp.vals = {};
  nxpBuildParams(it);
  $("fxPreview").hidden = false;
  const pane = $("fxPreview").parentElement;
  if (pane) pane.classList.add("previewing");
  document.querySelectorAll(".fx-row.sel").forEach((r) => r.classList.remove("sel"));
  const row = document.querySelector('.fx-row[data-native="' + it.key + '"]');
  if (row) { row.classList.add("sel"); if (row.scrollIntoView) row.scrollIntoView({ block: "nearest" }); }
  $("fxpApply").textContent = "挂到选区";
  const nrow = $("fxpNativeRow");
  if (nrow) nrow.hidden = false;
  const st = $("fxStatus");
  st.className = "fx-status";
  st.textContent = it.name + "（原生）· 先在 Affinity 里选中一个像素层，再点「挂到选区」";
  setPanelHint(it.name, ["滑杆=调参", "回车=挂到选区"]);
}

async function fxpNativeApply() {
  if (!fxp.it || !fxp.native || fxp.applying) return;
  const it = fxp.it;
  const st = $("fxStatus");
  fxp.applying = true;
  $("fxpApply").disabled = true;
  st.className = "fx-status run";
  st.textContent = "正在挂 " + it.name + " …（第一个原生滤镜要 5–6 s 预热）";
  try {
    const r = await invoke("native_apply", { filter: it.key, params: fxp.vals });
    const ms = (r && r.ms) || "?";
    st.className = "fx-status ok";
    st.textContent = "已挂原生滤镜 · " + it.name + " · " + ms + "ms";
    $("fxpMeta").textContent = (it.group || "") + " · " + it.key + " · " + ms + "ms";
    setPanelHint("已挂上", ["改参数=「改这一层」", "Esc=收起"]);
  } catch (e) {
    st.className = "fx-status err";
    st.textContent = "挂不上：" + shortErr(e);
  } finally {
    fxp.applying = false;
    $("fxpApply").disabled = false;
  }
}

function nxpDescribe(r) {
  if (!r) return "读不到当前层";
  const who = r.selDesc || r.selTag || "";
  if (r.filterKey) {
    const p = r.params ? JSON.stringify(r.params).slice(0, 90) : "";
    return "当前层是活滤镜：" + (who || r.filterKey) + " · " + p;
  }
  if (!who) return "当前没选中图层";
  return "当前层：" + who + "（不是活滤镜层）· " + (r.w || "?") + "×" + (r.h || "?");
}

async function nxpAction(kind) {
  if (!fxp.it || !fxp.native) return;
  const it = fxp.it;
  const st = $("fxStatus");
  try {
    let r = null;
    if (kind === "set") {
      st.className = "fx-status run";
      st.textContent = "改参数…";
      r = await invoke("native_set", { filter: it.key, params: fxp.vals });
      st.className = "fx-status ok";
      st.textContent = "已改参数 · " + it.name + " · " + ((r && r.ms) || "?") + "ms";
    } else if (kind === "detect") {
      r = await invoke("native_detect");
      st.className = "fx-status";
      st.textContent = nxpDescribe(r);
      if (r && r.filterKey && fxp.it && r.filterKey === fxp.it.key) {
        for (const k of Object.keys(fxp.vals)) {
          if (r.params && typeof r.params[k] === "number") fxp.vals[k] = r.params[k];
        }
        nxpBuildParams(fxp.it);
      }
    } else if (kind === "remove") {
      r = await invoke("native_remove");
      st.className = "fx-status ok";
      st.textContent = "已删掉这一层（撤销一步可还原）";
    } else if (kind === "undo") {
      r = await invoke("native_undo");
      st.className = "fx-status ok";
      st.textContent = "已撤销一步";
    }
  } catch (e) {
    st.className = "fx-status err";
    st.textContent = "失败：" + shortErr(e);
  }
}

function fxpClose() {
  fxp.it = null;
  fxp.native = false;
  const shot1 = $("fxpImg").parentElement;
  if (shot1) shot1.hidden = false;
  $("fxpImg").hidden = false;
  $("fxpApply").textContent = "应用";
  const nrow1 = $("fxpNativeRow");
  if (nrow1) nrow1.hidden = true;
  fxp.preset = "";
  fxp.srcKey = "";
  fxp.srcId = "";
  fxp.base = [];
  fxp.ov = {};
  const saveRow0 = $("fxpSaveRow");
  if (saveRow0) saveRow0.hidden = true;
  fxpRenderChain();
  fxp.seq++;
  clearTimeout(fxp.timer);
  $("fxPreview").hidden = true;
  const pane = $("fxPreview").parentElement;
  if (pane) pane.classList.remove("previewing");
  document.querySelectorAll(".fx-row.sel").forEach((r) => r.classList.remove("sel"));
}

function fxpSchedule(delay) {
  clearTimeout(fxp.timer);
  fxp.timer = setTimeout(() => fxpRun(), delay);
}

/* 后端抛回来的错误往往是一大段 traceback / JSON，提示行只放一句人话。 */
function shortErr(e) {
  let s = String((e && e.message) || e || "");
  const m = s.match(/"error"\s*:\s*"([^"]{1,240})"/);
  if (m) s = m[1];
  s = s.replace(/\s+/g, " ").trim();
  // 已知原因换成人话短句：面板里不该出现端口号和"MCP"这种词。
  if (/没连上 Affinity|6767/.test(s)) return "未连接 Affinity";
  return s.length > 90 ? s.slice(0, 90) + "…" : s;
}

async function fxpRun() {
  if (!fxp.it || fxp.applying) return;
  if (fxp.native) return;
  const seq = ++fxp.seq;
  const hint = $("fxpHint");
  hint.hidden = false;
  hint.textContent = fxp.srcKey ? "预览中…" : "无选区";
  $("fxpApply").disabled = true;
  try {
    const r = await invoke("affinity_preview", {
      plugin: "fx.filters",
      params: fxp.preset ? {} : Object.assign({ filter: fxp.it.name }, fxpSpec()),
      preset: fxp.preset || null,
      overrides: fxp.preset ? fxpOv() : null,
      srcId: fxp.srcId || null,
      srcKey: fxp.srcKey || null,
    });
    if (seq !== fxp.seq || !fxp.it) return;
    if (r && r.src_key) fxp.srcKey = r.src_key;
    if (r && r.src_id) fxp.srcId = r.src_id;
    if (r && Array.isArray(r.base) && r.base.join("|") !== (fxp.base || []).join("|")) {
      fxp.base = r.base;
      fxpRenderChain();
    }
    if (r && r.image) {
      $("fxpImg").src = r.image;
      hint.hidden = true;
      const stack = (r.stacked || 1) > 1 ? " · 叠成第 " + r.stacked + " 层" : "";
      $("fxpMeta").textContent = r.w + "×" + r.h + " · " + r.ms + "ms" + stack;
      $("fxpApply").disabled = false;
    } else {
      hint.textContent = "预览无图";
    }
  } catch (e) {
    if (seq !== fxp.seq) return;
    hint.hidden = false;
    hint.textContent = "预览失败：" + shortErr(e);
  }
}

async function fxpApply() {
  if (!fxp.it || fxp.applying) return;
  if (fxp.native) return fxpNativeApply();
  const it = fxp.it;
  const st = $("fxStatus");
  fxp.applying = true;
  $("fxpApply").disabled = true;
  st.className = "fx-status run";
  st.textContent = "正在应用 " + fxLabel(it.name) + " …";
  try {
    const r = await invoke("affinity_apply", {
      plugin: "fx.filters",
      params: fxp.preset ? {} : Object.assign({ filter: it.name }, fxpSpec()),
      preset: fxp.preset || null,
      overrides: fxp.preset ? fxpOv() : null,
    });
    if (r && (r.ok || r.node_id)) {
      const size = r.width ? r.width + "×" + r.height + " · " : "";
      const chainTxt = fxp.preset
        ? it.label + "（" + ((r.steps || []).map(fxLabel).join(" › ")) + "）"
        : (r.chained && r.filter
          ? r.filter.split(" → ").map((n) => fxLabel(n)).join(" → ")
          : fxLabel(it.name));
      const stackTxt = (r.stacked || 1) > 1 ? "（叠 " + r.stacked + " 个）" : "";
      st.className = "fx-status ok";
      st.textContent = "已落层 · " + chainTxt + stackTxt + " · " + size + (r.ms || "?") + "ms";
      fxpClose();
      setPanelHint("已应用", ["再点滤镜=叠加", "Esc=收起"]);
    } else {
      st.className = "fx-status err";
      st.textContent = "失败：" + shortErr((r && r.error) || "未知错误");
    }
  } catch (e) {
    st.className = "fx-status err";
    st.textContent = "失败：" + shortErr(e);
  } finally {
    fxp.applying = false;
    $("fxpApply").disabled = !fxp.it;
  }
}

$("fxpApply").addEventListener("click", () => fxpApply());
/* 原生滤镜的附加动作：改参 / 读当前层 / 删掉 / 撤销 */
for (const [id, kind] of [["fxpNSet", "set"], ["fxpNDetect", "detect"], ["fxpNRemove", "remove"], ["fxpNUndo", "undo"]]) {
  const b = $(id);
  if (b) b.addEventListener("click", () => nxpAction(kind));
}


/* 存为预设：把当前这套滑杆值原样交给后端（用户预设执行时不缩放，
   所以下次点开应用 = 你现在看到的这张图）。 */
async function fxpSaveAsPreset() {
  if (!fxp.it || fxp.preset) return;
  const nameEl = $("fxpSaveName");
  const name = ((nameEl && nameEl.value) || "").trim();
  const st = $("fxStatus");
  if (!name) {
    if (nameEl) nameEl.focus();
    st.className = "fx-status err";
    st.textContent = "先给这套参数起个名字";
    return;
  }
  const btn = $("fxpSaveBtn");
  if (btn) btn.disabled = true;
  try {
    const r = await invoke("preset_save", { name, steps: [{ filter: fxp.it.name, params: fxpSpec() }] });
    fxPresets = (await invoke("get_presets")).presets || [];
    renderFx();
    if (nameEl) nameEl.value = "";
    st.className = "fx-status ok";
    st.textContent = "已存为预设「" + name + "」（预设组最上面）";
    if (r && r.total) $("fxpMeta").textContent = "预设共 " + r.total + " 条";
  } catch (e) {
    st.className = "fx-status err";
    st.textContent = "存预设失败：" + shortErr(e);
  } finally {
    if (btn) btn.disabled = false;
  }
}
const saveBtnEl = $("fxpSaveBtn");
if (saveBtnEl) saveBtnEl.addEventListener("click", () => fxpSaveAsPreset());
const saveNameEl = $("fxpSaveName");
if (saveNameEl) saveNameEl.addEventListener("keydown", (e) => {
  if (e.key === "Enter") { e.stopPropagation(); fxpSaveAsPreset(); }
});
function fxpCancel() {
  fxpClose();
  const st = $("fxStatus");
  st.className = "fx-status";
  st.textContent = "已取消，文档没有改动";
  hintIdle();
}
$("fxpCancel").addEventListener("click", () => fxpCancel());

/* ---------- 底部快捷键提示（R5：CAD 式实时命令提示） ----------
   不轮播。判据只有一条：现在这个状态，用户接下来最可能要按哪几个键。
   数据源两条：host_state（宿主在不在 / 前台 / 最小化，Rust 直读 Win32）+ affinity_status（文档 / 选中 / 上一步）。
   面板收起 → 显示宿主上下文；面板展开 → 显示面板上下文；显式动作的提示用 hold 挡 ticker 几秒。 */
const KIND_CN = { raster: "像素层", filter: "滤镜层", curve: "曲线", text: "文本", image: "图像", group: "组", node: "图层" };
let hintSig = "";
let hintAt = 0;
let hintHold = 0;
let hintTick = 0;
let hintBusy = false;
let hostSt = { present: false, foreground: false, minimized: false };
let affSt = null;
let affAt = 0;
let lastOp = "";
let lastOpAt = 0;

function setPanelHint(ctx, items) {
  const c = $("hintCtx");
  const k = $("hintKeys");
  if (!c || !k) return;
  c.textContent = ctx || "";
  k.innerHTML = (items || []).map((it) => {
    const i = it.indexOf("=");
    const key = i < 0 ? it : it.slice(0, i);
    const label = i < 0 ? "" : it.slice(i + 1);
    return '<span class="hint-k">' + key + "</span>" + (label ? '<span class="hint-l">' + label + "</span>" : "");
  }).join("");
}
/* 唯一出口：面板里的提示条 + Affinity 里的提示条，同一份内容；同签名不重推 */
function setHint(ctx, items, holdMs) {
  const sig = (ctx || "") + "|" + (items || []).join("·");
  if (holdMs) hintHold = Date.now() + holdMs;
  if (sig === hintSig) return;
  hintSig = sig;
  hintAt = Date.now();
  setPanelHint(ctx, items);
  try { invoke("hint_set", { ctx: ctx || "", items: items || [] }).catch(() => {}); } catch (_) {}
}
function hintText(s, n) {
  s = String(s || "").replace(/\s+/g, " ").trim();
  return s.length > n ? s.slice(0, n - 1) + "…" : s;
}
function hintDesc(s) {
  /* 有的节点 description 是 JSON 串（实测形如 {"kind":...}），摆出来像乱码 → 丢掉，只留干净标题 */
  const t = String(s || "").trim();
  if (!t || t.charAt(0) === "{" || t.charAt(0) === "[" || t.indexOf("\"") >= 0) return "";
  return hintText(t, 10);
}
function activeTab() {
  const b = document.querySelector(".tab.active[data-tab]");
  return b ? b.dataset.tab : "plugins";
}
/* 面板自己的 idle 提示（只有面板开着才有意义；键位都是面板里真能按的） */
function idlePanelHint() {
  const t = activeTab();
  if (t === "fx") {
    if (fxp.it) return ["预览 " + fxTitle(fxp.it), ["←→↑↓=换预设", "空格=重刷预览", "回车=挂到选区"]];
    return ["滤镜库", ["←→↑↓=选滤镜", "空格=预览", "回车=挂到选区"]];
  }
  if (t === "settings") return ["设置", ["1/2/3=切页签", "Esc=收起面板"]];
  return ["插件", ["1/2/3=切页签", "Esc=收起面板"]];
}
/* 宿主上下文：先识别「当前正在做什么操作」，再按操作语义从 505 官方表取键位（R5 CAD 式随操作变化） */
function opHintsFor(text) {
  const S = window.AffShortcuts;
  return S ? S.opHints(text) : ["Ctrl+Z=撤销", "Ctrl+0=适应"];
}
function hostHintBase() {
  const st = affSt;
  if (!st || st.ok === false) return ["Affinity", opHintsFor("文档")];
  const docs = st.documents || [];
  const cur = docs.filter((d) => d.uuid === st.current)[0] || docs[0];
  if (!cur) return ["没有打开文档", opHintsFor("文档")];
  const title = hintText(String(cur.title || "未命名").replace(/\.[A-Za-z0-9]+$/, ""), 12);
  const now = Date.now();
  const opSig = cur.hist > 0 ? cur.hist + "|" + (cur.undo || "") : "";
  if (!opSig) {
    lastOp = "";
  } else if (opSig !== lastOp) {
    lastOp = opSig;
    lastOpAt = now;
  }
  const toolName = (hostSt && hostSt.tool && hostSt.tool.name) || "";
  if (lastOp && now - lastOpAt < 6000) {
    const d = hintText(lastOp.slice(lastOp.indexOf("|") + 1), 14);
    return ["刚做 " + (d || "一步操作"), opHintsFor(d + " " + toolName)];
  }
  if (cur.selectedCount > 0) {
    const k = KIND_CN[cur.selKind] || "图层";
    const ctx = cur.selRaster && cur.selection
      ? title + " · " + k + " " + cur.selection.w + "×" + cur.selection.h
      : title + " · " + k + (cur.selDesc ? " " + hintDesc(cur.selDesc) : "");
    const opText = k + " " + hintDesc(cur.selDesc || "") + " " + toolName;
    return [hintText(ctx, 26), opHintsFor(opText)];
  }
  return [title + " · 未选中图层", opHintsFor("文档 " + toolName)];
}
/* 当前工具：Rust 侧 toolwatch 从键盘推断（只在 Affinity 前台、无修饰键、焦点无文本光标时认单字母）。 */
function toolNow() {
  const t = hostSt && hostSt.tool;
  if (!t || !t.name) return null;
  return t.age < 45000 ? t : null;
}
/* 键位全部查官方表（R6：data/shortcuts.json 505 条）；当前工具或刚按的组合键排在提示条最前 */
function withTool(ctx, items) {
  const S = window.AffShortcuts;
  if (S) {
    const ch = S.comboHint();
    if (ch) return [hintText(ch, 30), items.slice(0, 2)];
  }
  const t = toolNow();
  if (!t) return [ctx, items];
  const hints = opHintsFor(t.name + " " + ctx);
  if (S) S.setTool(t);
  return [hintText(t.name + " · " + ctx, 30), hints];
}
function hostHint() { return withTool.apply(null, hostHintBase()); }

async function refreshHint() {
  if (hintBusy) return;
  hintBusy = true;
  try {
    if (expanded) {
      if (Date.now() >= hintHold) { const h = idlePanelHint(); setHint(h[0], h[1]); }
      return;
    }
    try { hostSt = (await invoke("host_state")) || hostSt; } catch (_) {}
    const live = !!(hostSt.present && hostSt.foreground && !hostSt.minimized);
    if (!live) { setHint("", []); return; }
    const now = Date.now();
    /* 用户不动手时不值问：一次 status 要 133ms 往返、吃掉 Affinity 约 52ms 主线程，
       所以按「距上次输入多久」分三档：刚动过 1.1s、停手 3.5s、久坐 15s —— 实测闲置时 Affinity CPU 增量为 0 */
    const idleMs = (hostSt && typeof hostSt.idle_ms === "number") ? hostSt.idle_ms : 0;
    /* 回声窗：提示条刚变过（6 秒内）说明用户正在连着操作 → 0.9s 一拍跟紧；
       否则按手停多久分三档退让。实测：静置一分钟 Affinity CPU 增量 16ms、管理器 31ms。 */
    const echo = Date.now() - hintAt < 6000;
    const gap = echo ? 900 : (idleMs < 2500 ? 1400 : (idleMs < 20000 ? 4000 : 15000));
    if (now - affAt > gap) {
      affAt = now;
      try {
        const st = await invoke("affinity_status");
        /* 撤销/删除的瞬间 Affinity 会给出「有选中但读不到类型」的半拍状态（实测标题会闪成「图层」）→ 丢掉这一次，保留上一次 */
        const docs = (st && st.documents) || [];
        const d = docs.filter((x) => x.uuid === st.current)[0] || docs[0];
        if (!(d && d.selectedCount > 0 && !d.selTag)) affSt = st;
      } catch (_) { affSt = null; }
    }
    const h = hostHint();
    setHint(h[0], h[1]);
  } finally {
    hintBusy = false;
  }
}
function hintIdle() {
  if (!expanded) return;
  if (Date.now() < hintHold) return;
  const h = idlePanelHint();
  setHint(h[0], h[1]);
}
function startHintTicker() {
  if (hintTick) return;
  if (window.AffShortcuts) window.AffShortcuts.load();
  try { TA.event.listen("tool-changed", () => { hintAt = 0; hintHold = 0; refreshHint(); }); } catch (_) {}
  try { TA.event.listen("key-combo", (ev) => {
    const S = window.AffShortcuts;
    if (S) S.setCombo(ev && ev.payload);
    hintHold = 0;
    refreshHint();
  }); } catch (_) {}
  refreshHint();
  hintTick = setInterval(() => { refreshHint(); }, 800);
}

function fxRowsVisible() {
  return Array.prototype.slice.call(document.querySelectorAll("#fxList .fx-tile"))
    .filter((r) => r.offsetParent !== null);
}
function fxMove(dir, cols) {
  const rows = fxRowsVisible();
  if (!rows.length) return;
  const c = cols || 1;
  let i = rows.findIndex((r) => r.classList.contains("sel"));
  let j;
  if (i < 0) j = dir > 0 ? 0 : rows.length - 1;
  else {
    j = i + dir;
    if (c > 1 && Math.abs(dir) < c && Math.floor(i / c) !== Math.floor(j / c)) j = i;
    j = Math.min(Math.max(j, 0), rows.length - 1);
  }
  rows.forEach((r) => r.classList.remove("sel"));
  rows[j].classList.add("sel");
  try { rows[j].scrollIntoView({ block: "nearest" }); } catch (_) {}
}
function fxOpenSelected() {
  const rows = fxRowsVisible();
  if (!rows.length) return;
  const row = rows.find((r) => r.classList.contains("sel")) || rows[0];
  row.click();
}

/* ---------- 设置页（置顶 / 呼出快捷键 / 随 Affinity 启动） ---------- */
const SET_PREFIX = 'affinity.settings.';
function getPref(k, dflt) { try { const v = localStorage.getItem(SET_PREFIX + k); return v == null ? dflt : JSON.parse(v); } catch (_) { return dflt; } }
function setPref(k, v) { try { localStorage.setItem(SET_PREFIX + k, JSON.stringify(v)); } catch (_) {} }

const settingsState = { hotkey: false, hosthook: false, autoexit: true, installed: false };
function setSwitch(key, name) {
  const sw = el('button', 'switch');
  sw.type = 'button'; sw.dataset.key = key;
  sw.setAttribute('role', 'switch'); sw.setAttribute('aria-label', name);
  sw.addEventListener('click', () => toggleSetting(key));
  return sw;
}
function paintSettings() {
  for (const sw of document.querySelectorAll('#settingsList .switch')) {
    if (!(sw.dataset.key in settingsState)) continue;
    const on = !!settingsState[sw.dataset.key];
    sw.classList.toggle('on', on);
    sw.setAttribute('aria-checked', on ? 'true' : 'false');
  }
}
async function toggleSetting(key) {
  const next = !settingsState[key];
  try {
    if (key === 'hotkey') { settingsState.hotkey = !!(await invoke('hotkey_set', { enabled: next })); }
    else if (key === 'login') { settingsState.login = !!(await invoke('login_set', { enabled: next })); }
    else if (key === 'hosthook') {
      settingsState.hosthook = !!(await invoke('hosthook_set', { enabled: next }));
      // 开「随 Affinity 启动」就必须同时开「随 Affinity 退出」，否则管理器起来了不走，
      // 用户关掉软件后它会一直留在托盘里（那又变成常驻了）。
      if (settingsState.hosthook) {
        try { settingsState.autoexit = !!(await invoke('autoexit_set', { enabled: true })); } catch (_) {}
      }
    }
    else if (key === 'autoexit') { settingsState.autoexit = !!(await invoke('autoexit_set', { enabled: next })); }
  } catch (e) { console.error('setting ' + key + ' failed', e); }
  paintSettings();
  if (key === 'hotkey') hintIdle();
}
function buildSettings() {
  const host = $('settingsList'); host.textContent = '';
  // 1 · 呼出面板：键帽是主角的一张卡
  const hot = el('div', 'set-card');
  hot.appendChild(el('div', 'set-cap', '窗口'));
  hot.appendChild(el('span', 'set-en', 'Window'));
  const hh = el('div', 'set-head');
  hh.appendChild(el('span', 'set-name', '呼出面板'));
  hh.appendChild(setSwitch('hotkey', '呼出面板'));
  hot.appendChild(hh);
  const keys = el('div', 'set-hot-keys');
  ['Ctrl', 'Alt', 'P'].forEach((k, i) => { if (i) keys.appendChild(el('i', null, '+')); keys.appendChild(el('kbd', null, k)); });
  hot.appendChild(keys);
  host.appendChild(hot);
  // 2 · 本机安装
  const inst = el('div', 'set-card');
  inst.appendChild(el('div', 'set-cap', '位置'));
  inst.appendChild(el('span', 'set-en', 'Install'));
  const ih = el('div', 'set-head');
  ih.appendChild(el('span', 'set-name', '本机安装'));
  if (settingsState.installed) {
    const chip = el('span', 'set-chip');
    chip.innerHTML = '<svg width="10" height="10" viewBox="0 0 10 10" aria-hidden="true"><path d="M1.5 5.2l2.3 2.3 4.7-5" fill="none" stroke="currentColor" stroke-width="1.2"/></svg>已在本机';
    ih.appendChild(chip);
  } else {
    const b = el('button', 'set-btn', '装到本机');
    b.type = 'button';
    b.title = '%LOCALAPPDATA%\\AffinityPlugin';
    b.addEventListener('click', async () => {
      const before = b.textContent; b.textContent = '安装中…';
      try { await invoke('install_self'); settingsState.installed = true; buildSettings(); }
      catch (e) { b.textContent = before; b.title = String(e); console.error('install_self', e); }
    });
    ih.appendChild(b);
  }
  inst.appendChild(ih);
  host.appendChild(inst);
  // 3 · 随 Affinity：一对开关并在一张卡里
  const pair = el('div', 'set-card');
  pair.appendChild(el('div', 'set-cap', '随 Affinity'));
  pair.appendChild(el('span', 'set-en', 'Host'));
  const cells = el('div', 'set-pair');
  ['hosthook', 'autoexit'].forEach((key) => {
    const cell = el('div', 'set-cell');
    const name = key === 'hosthook' ? '启动时打开' : '退出后关闭';
    cell.appendChild(el('span', 'set-name', name));
    cell.appendChild(setSwitch(key, name));
    cells.appendChild(cell);
  });
  pair.appendChild(cells);
  host.appendChild(pair);
  host.appendChild(el('div', 'sheet-scale'));
  const sFoot = el('div', 'set-foot');
  sFoot.appendChild(el('span', 'set-foot-k', '图签'));
  const sFootV = el('span', 'set-foot-v', 'AFFINITY PLUGIN');
  sFoot.appendChild(sFootV);
  host.appendChild(sFoot);
  try { TA.app.getVersion().then(function (v) { if (v) sFootV.textContent = 'AFFINITY PLUGIN · v' + v; }).catch(function () {}); } catch (_) {}
  $('settingsMeta').textContent = '';
  paintSettings();
}
async function initInstallState() {
  try { const st = await invoke('install_state'); settingsState.installed = !!(st && st.installed); } catch (_) {}
}
async function initSettings() {
  try { settingsState.hosthook = !!(await invoke('hosthook_get')); } catch (_) {}
  try { settingsState.autoexit = !!(await invoke('autoexit_get')); } catch (_) {}
  try { settingsState.hotkey = !!(await invoke('hotkey_state')); } catch (_) {}
  paintSettings();
  hintIdle();
}
buildSettings();
initInstallState().finally(() => buildSettings());
initSettings();
startHintTicker();
try {
  TA.event.listen('affinity-hotkey', () => { if (expanded) collapse(); else expand().then(() => win.setFocus().catch(() => {})); });
} catch (_) {}
