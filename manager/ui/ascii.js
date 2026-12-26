/* ascii.studio — 独立矢量插件面板（滤镜库页签内单独入口，不并入像素滤镜链）
   参数元数据随包 data/ascii-meta.json；预览走 Rust ascii_preview，落层走 Rust daemon_send → affinity-daemon.js doAscii。 */
(function () {
  'use strict';
  const S = { open: false, meta: null, cfg: {}, timer: 0, seq: 0, busy: false };
  const $ = (id) => document.getElementById(id);
  const el = (tag, cls, txt) => {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (txt != null) n.textContent = String(txt);
    return n;
  };

  function metaParam(key) {
    return ((S.meta && S.meta.params) || []).find((p) => p.key === key) || {};
  }
  function defCfg() {
    const out = {};
    for (const p of ((S.meta && S.meta.params) || [])) out[p.key] = p.def;
    return out;
  }
  function visibleKeys() {
    const f = Number(S.cfg.filter || 0);
    const keys = ['filter', 'style', 'cols'];
    if (f === 0 || f === 1 || f === 4 || f === 5) keys.push('contrast');
    if (f === 4) keys.push('floatThreshold');
    if (f === 5) keys.push('lineThreshold');
    if (f === 6) keys.push('regionLevels', 'wireColor');
    return keys;
  }
  function status(txt, cls) {
    const st = $('fxStatus');
    if (!st) return;
    st.className = 'fx-status' + (cls ? ' ' + cls : '');
    st.textContent = txt || '';
  }
  function renderParams() {
    const box = $('ascParams');
    box.innerHTML = '';
    for (const key of visibleKeys()) {
      const p = metaParam(key);
      const row = el('label', 'asc-row');
      row.appendChild(el('span', 'asc-k', p.label || key));
      if (p.type === 'select') {
        const sel = el('select', 'asc-sel');
        for (const it of (p.items || [])) {
          const o = el('option', null, it.t);
          o.value = String(it.v);
          if (String(it.v) === String(S.cfg[key])) o.selected = true;
          sel.appendChild(o);
        }
        sel.addEventListener('change', () => {
          S.cfg[key] = Number(sel.value);
          renderParams();
          schedulePreview();
        });
        row.appendChild(sel);
      } else {
        const inp = el('input', 'asc-rng');
        inp.type = 'range';
        inp.min = String(p.min); inp.max = String(p.max); inp.step = String(p.step || 1);
        inp.value = String(S.cfg[key]);
        const val = el('span', 'asc-v', S.cfg[key]);
        inp.addEventListener('input', () => {
          S.cfg[key] = Number(inp.value);
          val.textContent = inp.value;
          schedulePreview();
        });
        row.appendChild(inp);
        row.appendChild(val);
      }
      box.appendChild(row);
    }
  }
  function schedulePreview() {
    clearTimeout(S.timer);
    S.timer = setTimeout(preview, 220);
  }
  async function preview() {
    if (!S.open) return;
    const seq = ++S.seq;
    const hint = $('ascHint');
    const img = $('ascImg');
    hint.hidden = false;
    hint.textContent = '读取选区…';
    try {
      const r = await window.__TAURI__.core.invoke('ascii_preview', { params: S.cfg });
      if (seq !== S.seq) return;
      const dataUrl = r && (r.image || r.preview);
      if (r && r.ok && dataUrl) {
        img.src = dataUrl;
        hint.hidden = true;
        $('ascMeta').textContent = (r.meta && r.meta.cols ? r.meta.cols + '×' + r.meta.rows + ' · ' + (r.meta.elements || 0) + ' 元素' : '');
      } else {
        hint.textContent = (r && r.error) || '无选区 · 请先在 Affinity 选中图片图层';
      }
    } catch (e) {
      if (seq !== S.seq) return;
      hint.textContent = '预览失败：' + ((e && e.message) || String(e));
    }
  }
  async function apply() {
    if (S.busy) return;
    S.busy = true;
    const btn = $('ascApply');
    btn.disabled = true;
    btn.textContent = '生成中…';
    status('正在 Affinity 里生成可编辑矢量…');
    try {
      const r = await window.__TAURI__.core.invoke('daemon_send', { cmd: 'ascii', args: { cfg: S.cfg } });
      if (r && r.ok) {
        const n = r.result && r.result.result;
        status('已生成矢量分组：' + ((n && n.shapes) || '?') + ' 个节点' + (n && n.replaced ? '（已替换旧结果）' : ''), 'ok');
        close();
      } else {
        status('生成失败：' + ((r && r.note) || '未知错误'), 'err');
      }
    } catch (e) {
      status('生成失败：' + String(e && e.message ? e.message : e), 'err');
    } finally {
      S.busy = false;
      btn.disabled = false;
      btn.textContent = '生成矢量';
    }
  }
  function close() {
    S.open = false;
    const box = $('ascPreview');
    if (box) box.hidden = true;
    const fx = $('fxPreview');
    if (fx) fx.hidden = true;
    status('');
    if (window.AffPanelSize) window.AffPanelSize.set(298, 418);
  }
  async function open() {
    if (!S.meta) {
      try {
        const r = await fetch('./data/ascii-meta.json');
        S.meta = await r.json();
      } catch (e) { S.meta = { params: [] }; }
    }
    S.cfg = defCfg();
    const fx = $('fxPreview');
    if (fx) fx.hidden = true;
    $('ascPreview').hidden = false;
    $('ascImg').removeAttribute('src');
    $('ascHint').hidden = false;
    $('ascHint').textContent = '无选区';
    $('ascMeta').textContent = '';
    status('');
    renderParams();
    S.open = true;
    if (window.AffPanelSize) window.AffPanelSize.set(340, 540);
    preview();
  }
  window.AffAsc = { open, close, apply, count: 1, isOpen: () => S.open };
  window.addEventListener('DOMContentLoaded', () => {
    const c = $('ascCancel');
    const a = $('ascApply');
    if (c) c.addEventListener('click', close);
    if (a) a.addEventListener('click', apply);
    document.querySelectorAll('.tab').forEach((t) => {
      t.addEventListener('click', () => { if (S.open && t.dataset.tab !== 'fx') close(); });
    });
  });
})();
