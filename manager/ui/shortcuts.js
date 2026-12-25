/* R6 全量官方快捷键表（Affinity Help 官方表 505 条，随包 data/shortcuts.json）
   仅服务「快捷键提示」条：当前工具键位与组合键实时回显全部从这张表查，不猜键位。 */
(function () {
  let data = { photo: [], design: [] };
  let loaded = false;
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
    'Ctrl+O': '打开文档', 'Ctrl+E': '向下合并', 'Ctrl+F': '重复滤镜',
    'Ctrl+S': '保存', 'Ctrl+Alt+Shift+S': '导出', 'O': '裁切覆盖',
    'Ctrl+L': '锁定', 'Ctrl+Shift+R': '重命名图层', 'Alt+Ctrl+A': '全选图层'
  };
  LABEL[ZOOM_KEYS[0]] = '适应';
  LABEL[ZOOM_KEYS[1]] = '100%';
  /* R5 核心：操作 → 官方快捷键语义映射。输入是实时操作信号（撤销历史描述、当前工具、选中节点、
     上下文栏控件名、插件动作），输出只从 505 条官方表取真实存在的键位，不出现静态速查表。 */
  const OP_RULES = [
    { id: 'brush', name: '绘制', test: /画笔|笔刷|笔划|描边|brush|drawing/i, keys: ['[ ]', 'Ctrl+Z'] },
    { id: 'erase', name: '擦除', test: /擦除|橡皮|擦掉|erase/i, keys: ['Ctrl', 'Ctrl+Z'] },
    { id: 'transform', name: '移动变换', test: /移动|变换|旋转|调整大小|缩放大小|位移|transform/i, keys: ['Shift-拖动', 'Ctrl+Z'] },
    { id: 'select', name: '选取', test: /选区|选取|选框|套索|全选|取消选择|select/i, keys: ['Ctrl+A', 'Ctrl+D'] },
    { id: 'layer', name: '图层', test: /图层|新建|复制|合并|重命名|锁定|layer/i, keys: ['Ctrl+Shift+N', 'Ctrl+J', 'Ctrl+E'] },
    { id: 'crop', name: '裁切', test: /裁切|裁剪|crop/i, keys: ['O', 'Ctrl+Z'] },
    { id: 'text', name: '文本', test: /文本|字符|段落|文字|text/i, keys: ['Ctrl+T', 'Ctrl+Z'] },
    { id: 'fill', name: '填充颜色', test: /填充|渐变|颜色|前景|背景|fill/i, keys: ['X', 'Shift+X', 'D'] },
    { id: 'filter', name: '滤镜', test: /滤镜|效果|模糊|锐化|filter/i, keys: ['Ctrl+F', 'Ctrl+Z'] },
    { id: 'doc', name: '文档', test: /文档|画布|保存|导出|打开|document/i, keys: ['Ctrl+S', 'Ctrl+Alt+Shift+S'] },
    { id: 'view', name: '视图', test: /视图|缩放|平移|显示|view/i, keys: [ZOOM_KEYS[0], ZOOM_KEYS[1]] }
  ];
  function classifyOp(text) {
    const s = String(text || '');
    return OP_RULES.filter((r) => r.test.test(s));
  }
  function officialRow(rawKey) {
    const r = data.photo.filter((x) => x.keys === rawKey)[0] || data.design.filter((x) => x.keys === rawKey)[0];
    if (!r) return null;
    const label = LABEL[rawKey] || (r.action.length > 8 ? r.action.slice(0, 7) + '…' : r.action);
    return shortKey(rawKey) + '=' + label;
  }
  /* 全 505 条都参与按操作匹配：长片段命中优先，不再只用 OP_RULES 里手挑的几十个键 */
  function officialMatches(opText, limit) {
    const s = String(opText || '').toLowerCase().replace(/&gt;/g, '>').replace(/&lt;/g, '<');
    if (!s) return [];
    const src = data.photo.concat(data.design);
    const scored = [];
    for (const r of src) {
      const act = String(r.action || '').toLowerCase().replace(/&gt;/g, '>').replace(/&lt;/g, '<');
      if (act.length < 2) continue;
      let score = 0;
      for (let n = 2; n <= Math.min(4, act.length); n++) {
        for (let i = 0; i + n <= act.length; i++) {
          if (s.indexOf(act.slice(i, i + n)) >= 0) score += n * n;
        }
      }
      if (score > 0) scored.push({ r: r, score: score });
    }
    scored.sort((a, b) => b.score - a.score);
    const out = [], seen = {};
    for (const hit of scored) {
      const k = norm(hit.r.keys);
      if (!k || seen[k]) continue;
      seen[k] = 1;
      const act = hit.r.action.length > 8 ? hit.r.action.slice(0, 7) + '…' : hit.r.action;
      out.push(shortKey(hit.r.keys) + '=' + act);
      if (out.length >= (limit || 4)) break;
    }
    return out;
  }
  function opHints(opText, opts) {
    const o = opts || {};
    const max = o.max || 2;
    const hits = classifyOp(opText);
    const out = [], seen = {};
    const add = (raw) => {
      const n = norm(raw);
      if (seen[n]) return;
      const line = officialRow(raw);
      if (line) { seen[n] = 1; out.push(line); }
    };
    for (const r of hits) for (const k of r.keys) if (out.length < max) add(k);
    for (const line of officialMatches(opText, max)) {
      if (out.length >= max) break;
      const n = norm(line.slice(0, line.indexOf('=')));
      if (!seen[n]) { seen[n] = 1; out.push(line); }
    }
    if (!out.length) { add('Ctrl+Z'); add(ZOOM_KEYS[0]); }
    return out;
  }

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
  async function load() {
    if (loaded) return;
    try {
      const r = await fetch('./data/shortcuts.json');
      if (!r.ok) throw new Error('HTTP ' + r.status);
      const j = await r.json();
      data = { photo: j.photo || [], design: j.design || [] };
      loaded = true;
    } catch (_) {
    }
  }
  window.AffShortcuts = {
    load, count, rows, norm, shortKey, findByNormKey, toolMatches, toolHints,
    setCombo, comboHint, classifyOp, opHints, officialMatches, setTool: (t) => {
      const changed = (currentTool && currentTool.name) !== (t && t.name);
      currentTool = t;
      return changed;
    }
  };
})();
