p="app.js"; s=open(p,encoding="utf-8").read()

helpers = '''function collectParams(it) {'''
new_helpers = '''function getEffectId(it) { try { return localStorage.getItem('affinity.effect.' + it.id) || ''; } catch (_) { return ''; } }
function setEffectId(it, id) {
  try {
    if (id) localStorage.setItem('affinity.effect.' + it.id, id);
    else localStorage.removeItem('affinity.effect.' + it.id);
  } catch (_) {}
}

function collectParams(it) {'''
assert helpers in s
s = s.replace(helpers, new_helpers, 1)

old_click = '''      const plugin = it.kind === 'filter' ? 'fx.filters' : 'cutout.auto';
      const r = await invoke('affinity_apply', { plugin, params: collectParams(it) });
      if (r && r.ok) {
        line.textContent = '已落层 · ' + r.width + '×' + r.height + ' · ' + r.ms + 'ms（' + (r.filter || '') + '）';
        affState = null;
        refreshAffBox(line, true);
      } else {'''
new_click = '''      const plugin = it.kind === 'filter' ? 'fx.filters' : 'cutout.auto';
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
      } else {'''
assert old_click in s
s = s.replace(old_click, new_click, 1)

# 「重新落一层」按钮：扔掉旧效果记录，强制新建
old_re = '''  const re = el('button', 'mini', '刷新连接');'''
new_re = '''  const relayer = el('button', 'mini', '重新落一层');
  relayer.type = 'button';
  relayer.title = '扔掉这个插件的调参记录，下一按就新建一层（默认是原地改参数）';
  relayer.addEventListener('click', () => {
    setEffectId(it, '');
    line.textContent = '已解除绑定：下一次点「应用」会新建一层';
  });
  row.appendChild(relayer);
  const re = el('button', 'mini', '刷新连接');'''
assert old_re in s
s = s.replace(old_re, new_re, 1)

open(p,"w",encoding="utf-8").write(s)
print("app.js patched")
