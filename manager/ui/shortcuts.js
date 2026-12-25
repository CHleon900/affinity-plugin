/* R6 全量官方快捷键表（Affinity Help 官方表 505 条，随包 data/shortcuts.json）
   提示条、快捷键页、组合键实时回显全部从这张表查，不猜键位。 */
(function () {
  let data = { photo: [], design: [] };
  let loaded = false;
  let scope = 'all';
  let toolOnly = false;
  let combo = '';
  let comboAt = 0;
  let currentTool = null;

  const TOOL_KEY = {
    '视图': 'H', '移动': 'V', '拾色器': 'I', '裁切': 'C', '选取画笔': 'W',
    '选框': 'M', '徒手选取': 'L', '填充/渐变': 'G', '画笔': 'B', '颜色替换': 'R',
    '像素': 'Y', '擦除': 'E', '淡化/燃烧': 'O', '克隆': 'K', '涂抹': 'S',
    '修版': 'J', '钢笔/节点': 'P', '缩放': 'Z', '形状': 'U', '文本': 'T'
  };
  const TOOL_PAT = {
    '画笔': /画笔|笔宽|不透明度/, '擦除': /擦除/, '涂抹': /涂抹/, '克隆': /克隆/,
    '修版': /修版/, '颜色替换': /颜色替换/, '淡化/燃烧': /淡化|燃烧/,
    '选框': /选框|选择框|取消选择|全选/, '徒手选取': /徒手|套索|选择多个|取消选择/,
    '选取画笔': /选取画笔|整体选择|加选|取消选择/, '钢笔/节点': /钢笔|节点/,
    '缩放': /缩放|适应|100%/, '视图': /视图|平移|缩放|适应/, '文本': /文本|字符|段落/,
    '形状': /形状|曲线|笔画宽度/, '移动': /移动|变换/, '裁切': /裁切/,
    '填充/渐变': /填充|渐变|颜色选择器/, '像素': /像素/, '拾色器': /拾色器|颜色选择器/
  };
  const PREFER = {
    '画笔': ['[ ]', 'Ctrl+Z'], '擦除': ['Ctrl', 'Ctrl+Z'], '涂抹': ['[ ]', 'Ctrl+Z'],
    '克隆': ['[ ]', 'Ctrl+Z'], '修版': ['[ ]', 'Ctrl+Z'], '颜色替换': ['[ ]', 'Ctrl+Z'],
    '淡化/燃烧': ['[ ]', 'Ctrl+Z'], '选框': ['Ctrl+A', 'Ctrl+D'],
    '徒手选取': ['Shift-单击', 'Ctrl+D'], '选取画笔': ['Shift-单击', 'Ctrl+D'],
    '钢笔/节点': ['[ ]', 'Ctrl+Z'], '文本': ['Ctrl+T', 'Ctrl+Z'],
    '形状': ['[ ]', 'Ctrl+Z'], '移动': ['Shift-拖动', 'Ctrl+Z'],
    '裁切': ['Shift+O', 'Ctrl+Z'], '填充/渐变': ['X', 'Shift+X'],
    '像素': ['Ctrl+9', 'Ctrl+Shift+I'], '拾色器': ['X', 'D']
  };
  const ZOOM_KEYS = ['Ctrl+0（或双击“视图工具”图标）', 'Ctrl+1（或双击“缩放工具”图标）'];
  PREFER['缩放'] = ZOOM_KEYS;
  PREFER['视图'] = ZOOM_KEYS;
  const LABEL = {
    '[ ]': '笔宽', 'Ctrl+Z': '撤销', 'Ctrl+Shift+Z': '重做', 'Ctrl': '像素擦除',
    'Ctrl+A': '全选', 'Ctrl+D': '取消选择', 'Shift-单击': '加选', 'Shift-拖动': '限向移动',
    'Ctrl+T': '字符面板', 'Shift+O': '裁切覆盖', 'X': '切前景/背景', 'Shift+X': '换前/背景',
    'D': '黑白复位', 'Ctrl+9': '像素大小', 'Ctrl+Shift+I': '反选', 'Ctrl+J': '复制',
    'Ctrl+Shift+N': '新建图层', 'Ctrl+Shift+E': '合并选定', 'Ctrl+N': '新建文档',
    'Ctrl+O': '打开文档'
  };
  LABEL[ZOOM_KEYS[0]] = '适应';
  LABEL[ZOOM_KEYS[1]] = '100%';

  function shortKey(k) {
    return String(k || '').replace(/（[^）]*）/g, '').replace(/\s+/g, ' ').trim();
  }
  function norm(s) {
    const rank = { ctrl: 0, alt: 1, shift: 2 };
    const parts = shortKey(s).replace(/\s+/g, '').toLowerCase().split('+');
    const mods = [], rest = [];
    for (const p of parts) { if (p in rank) mods.push(p); else if (p) rest.push(p); }
    mods.sort((a, b) => rank[a] - rank[b]);
    return mods.concat(rest).join('+');
  }
  function rows(which) {
    const tag = which === 'all' ? '' : (which === 'photo' ? '照' : '设');
    const src = which === 'photo' ? data.photo : (which === 'design' ? data.design : data.photo.concat(data.design));
    return src.map((r, i) => ({ action: r.action, keys: r.keys, app: which === 'all' ? (i < data.photo.length ? '照' : '设') : tag }));
  }
  function count() { return data.photo.length + data.design.length; }
  function findByNormKey(k) {
    const n = norm(k);
    if (!n) return [];
    return rows('all').filter((r) => norm(r.keys) === n);
  }
  function toolMatches(row, name) {
    const pat = TOOL_PAT[name];
    const letter = (TOOL_KEY[name] || '').toLowerCase();
    const k = norm(row.keys);
    if (letter && k === letter) return true;
    if (k === 'ctrl+z' || k === 'ctrl+shift+z') return true;
    return !!(pat && pat.test(row.action || ''));
  }
  function toolHints(name) {
    const pref = PREFER[name] || ['Ctrl+Z', ZOOM_KEYS[0]];
    const out = [];
    for (const raw of pref) {
      const row = data.photo.filter((r) => r.keys === raw)[0];
      if (!row) continue;
      const label = LABEL[raw] || (row.action.length > 8 ? row.action.slice(0, 7) + '…' : row.action);
      out.push(shortKey(raw) + '=' + label);
    }
    return out.length ? out.slice(0, 2) : ['Ctrl+Z=撤销', 'Ctrl+0=适应'];
  }
  function setCombo(s) {
    combo = String(s || '');
    comboAt = Date.now();
    return findByNormKey(combo);
  }
  function comboHint() {
    if (!combo || Date.now() - comboAt > 2600) return null;
    const hits = findByNormKey(combo);
    if (!hits.length) return null;
    const act = hits[0].action.length > 13 ? hits[0].action.slice(0, 12) + '…' : hits[0].action;
    return '刚按 ' + combo + ' · ' + act;
  }
  function esc(s) {
    return String(s || '').replace(/[&<>"']/g, (c) => ({
      '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
    }[c]));
  }
  function render() {
    const box = document.getElementById('scList');
    const meta = document.getElementById('scCount');
    const chip = document.getElementById('scToolChip');
    if (!box) return;
    if (chip) {
      chip.hidden = !currentTool;
      chip.textContent = currentTool ? '当前工具 · ' + currentTool.name : '当前工具';
      chip.classList.toggle('active', toolOnly);
    }
    if (!loaded) return;
    const input = document.getElementById('scSearch');
    const q = ((input && input.value) || '').trim().toLowerCase();
    const qn = q ? norm(q) : '';
    const list = rows(scope).filter((r) => {
      if (toolOnly && currentTool && !toolMatches(r, currentTool.name)) return false;
      if (!q) return true;
      return (r.action || '').toLowerCase().indexOf(q) >= 0
        || String(r.keys || '').toLowerCase().indexOf(q) >= 0
        || (qn && norm(r.keys).indexOf(qn) >= 0);
    });
    if (meta) meta.textContent = list.length + ' / ' + count() + ' 条';
    box.innerHTML = list.length
      ? list.map((r) => '<div class="sc-row"><span class="sc-key">' + esc(r.keys)
          + '</span><span class="sc-act">' + esc(r.action) + '</span><span class="sc-src">' + r.app + '</span></div>').join('')
      : '<div class="sc-empty">没有匹配的官方快捷键</div>';
  }
  function wire() {
    document.querySelectorAll('.sc-chip[data-scope]').forEach((b) => {
      b.addEventListener('click', () => {
        scope = b.dataset.scope;
        document.querySelectorAll('.sc-chip[data-scope]').forEach((x) => x.classList.toggle('active', x === b));
        render();
      });
    });
    const chip = document.getElementById('scToolChip');
    if (chip) chip.addEventListener('click', () => { toolOnly = !toolOnly; render(); });
    const input = document.getElementById('scSearch');
    if (input) input.addEventListener('input', render);
  }
  async function load() {
    if (loaded) { render(); return; }
    try {
      const r = await fetch('./data/shortcuts.json');
      if (!r.ok) throw new Error('HTTP ' + r.status);
      const j = await r.json();
      data = { photo: j.photo || [], design: j.design || [] };
      loaded = true;
      render();
    } catch (e) {
      const box = document.getElementById('scList');
      if (box) box.innerHTML = '<div class="sc-empty">官方快捷键表读取失败：' + esc(e.message || e) + '</div>';
    }
  }
  wire();
  window.AffShortcuts = {
    load, render, count, rows, norm, shortKey, findByNormKey, toolMatches, toolHints,
    setCombo, comboHint, setTool: (t) => {
      const changed = (currentTool && currentTool.name) !== (t && t.name);
      currentTool = t;
      return changed;
    }
  };
})();
