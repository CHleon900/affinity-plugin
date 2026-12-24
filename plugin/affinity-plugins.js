/*
 * affinity-plugins.js — Affinity 原生效果桥（SDK 内唯一入口）
 *
 * 2026-12-17 23:45 用户纠正：管理器独立只指外壳；效果必须像 Affinity 原生那样作用在文档内，
 * 保留图层与可随时回调的可调参数（禁止「选图→跑→存 out PNG→再导入」）。
 *
 * 做法：选中像素图层 → 读像素 → 存一份源像素 .raw → 调本地效果后端 (/v1/file/fx/style 或 /v1/file/auto)
 * → 把结果 PNG 作为新图层插回文档（doc.addNode）→ userDescription 写 affinityFx 配方。
 * 再次运行本脚本并选中该效果图层，会读出 userDescription 的配方、回填参数 → 重算 → 删旧层换新层。
 * 原图层不动；配方存在图层自己的 userDescription 里，存盘后仍随文档走。
 */
'use strict';

const { app } = require('/application.js');
const { Dialog, DialogResult } = require('/dialog.js');
const { Document } = require('/document.js');
const { ImageNodeDefinition } = require('/nodes.js');
const { Bitmap, RasterFormat } = require('/rasterobject.js');
const { File, FileSystemApi } = require('/fs.js');
const { HttpRequest, RequestMethod } = require('/network.js');
const { UnitType } = require('/units.js');

const SERVER_HINT = 'http://127.0.0.1:8799';
const CONFIG_PATH = "D:\\02-Projects\\dshplace\\affinity-plugin\\plugin\\config\\plugins.json";
const WORKDIR = "D:\\02-Projects\\dshplace\\affinity-plugin\\_work\\native";
const TIMEOUT_SEC = 900;
const RECIPE_TAG = 'affinityFx:';
const RECIPE_VERSION = 1;

function readEndpoint() {
    try {
        const p = CONFIG_PATH.replace(/plugins\.json$/, 'endpoint.json');
        const o = JSON.parse(File.readAll(p).toString('utf8'));
        if (o && o.port) return 'http://127.0.0.1:' + o.port;
    } catch (e) { /* 后端没起过：用默认端口 */ }
    return null;
}
const SERVER = readEndpoint() || SERVER_HINT;

// ---- HTTP（SDK 的 HttpRequest 只能 GET；文件通道靠本地 path 传像素）-----------
function ensureDir(path) {
    const dir = path.replace(/[\\/][^\\/]+$/, '');
    try { FileSystemApi.createDirectories(dir); } catch (e) {}
}
function writeRaw(path, u8) {
    ensureDir(path);
    const f = File.create(path, 'wb');
    try { f.write(u8, u8.length); } finally { f.close(); }
}
function getJsonAny(url) {
    const req = HttpRequest.create(url, RequestMethod.Get);
    req.setTimeoutInSec(TIMEOUT_SEC);
    const res = req.do();
    const content = res && res.response ? res.response.content : '';
    try { return JSON.parse(content); } catch (e) {
        throw new Error('server returned non-JSON: ' + String(content).slice(0, 300));
    }
}
function getJsonOk(url) {
    const p = getJsonAny(url);
    if (!p || p.ok !== true) throw new Error('server error: ' + ((p && p.error) || 'not ok'));
    return p;
}
function ping() {
    try {
        const req = HttpRequest.create(SERVER + '/v1/ping', RequestMethod.Get);
        req.setTimeoutInSec(5);
        const res = req.do();
        if (!res || !res.response) return null;
        return JSON.parse(res.response.content);
    } catch (e) { return null; }
}
function loadPlugins() {
    try {
        const ov = getJsonAny(SERVER + '/v1/plugins');
        if (ov && Array.isArray(ov.items)) return ov.items;
    } catch (e) {}
    return [];
}
let _fxNames = null;
function fxStyleNames(fallback) {
    if (_fxNames) return _fxNames;
    try {
        const c = getJsonAny(SERVER + '/v1/fx');
        if (c && Array.isArray(c.styles) && c.styles.length) {
            _fxNames = c.styles.map(function (s) { return s.name; });
            return _fxNames;
        }
    } catch (e) {}
    return fallback || [];
}

// ---- 像素 → 源文件 -------------------------------------------------------
function rawFmt(width, height, bytes) {
    const px = width * height;
    if (bytes === px * 4) return 'rgba';
    if (bytes === px * 3) return 'rgb';
    if (bytes === px) return 'gray';
    throw new Error('unexpected pixel buffer: ' + bytes + ' bytes for ' + width + 'x' + height);
}
function readSelectedPixels(doc) {
    const node = doc.selection ? doc.selection.firstNode : null;
    if (!node) throw new Error('请先选中一个像素图层（Image / Pixel layer）');
    const ri = node.rasterInterface;
    if (!ri) throw new Error('选中的图层没有栅格像素（请选 Image / Pixel 图层）');
    const width = ri.width;
    const height = ri.height;
    const u8 = new Uint8Array(ri.createCompatibleBuffer(true).buffer);
    return { width: width, height: height, u8: u8, fmt: rawFmt(width, height, u8.length) };
}
function newSourcePath() {
    return WORKDIR + '\\src_' + Date.now() + '_' + Math.floor(Math.random() * 1000000) + '.raw';
}
function newOutPath() {
    return WORKDIR + '\\out_' + Date.now() + '_' + Math.floor(Math.random() * 1000000) + '.png';
}

// ---- 配方（存在图层的 userDescription，存盘后仍可读回）------------------
function encodeDescription(recipe) {
    return describeRecipe(recipe) + ' | ' + RECIPE_TAG + JSON.stringify(recipe);
}
function parseRecipe(text) {
    if (!text) return null;
    const s = String(text);
    const i = s.indexOf(RECIPE_TAG);
    if (i < 0) return null;
    try {
        const r = JSON.parse(s.slice(i + RECIPE_TAG.length));
        if (r && r.v === RECIPE_VERSION && typeof r.plugin === 'string' && r.params) return r;
    } catch (e) {}
    return null;
}
function describeRecipe(r) {
    if (!r || !r.params) return '效果';
    const p = r.params;
    if (r.plugin === 'fx.filters') return 'fx·' + (p.filter || '?') + '·' + p.intensity + '%·' + (p.scale || 'down');
    if (r.plugin === 'cutout.auto') return 'cutout·' + (p.model || 'auto') + '·' + (p.alpha || 'decontaminate');
    return r.plugin;
}

// ---- 调用效果后端（沿用文件通道：本地 raw in → PNG out）------------------
function buildRequestUrl(recipe, outPath) {
    const q = [
        'in=' + encodeURIComponent(recipe.src),
        'out=' + encodeURIComponent(outPath),
        'w=' + recipe.w,
        'h=' + recipe.h,
        'fmt=' + recipe.fmt,
    ].join('&');
    if (recipe.plugin === 'fx.filters') {
        const p = recipe.params || {};
        const spec = JSON.stringify({ intensity: Number(p.intensity) / 100 });
        return SERVER + '/v1/file/fx/style?' + q + '&name=' + encodeURIComponent(p.filter || 'photocopy') +
            '&spec=' + encodeURIComponent(spec) + '&ppm=11.811&scale=' + encodeURIComponent(p.scale || 'down');
    }
    if (recipe.plugin === 'cutout.auto') {
        const p = recipe.params || {};
        return SERVER + '/v1/file/auto?' + q + '&model=' + encodeURIComponent(p.model || 'auto') +
            '&alpha=' + encodeURIComponent(p.alpha || 'decontaminate');
    }
    throw new Error('不支持的插件: ' + recipe.plugin);
}
function applyRecipe(recipe) {
    const outPath = newOutPath();
    return getJsonOk(buildRequestUrl(recipe, outPath));
}
function addResultLayer(doc, out, recipe) {
    const pngPath = out && out.out;
    if (!pngPath) throw new Error('后端没有返回 out 路径');
    const bmp = Bitmap.loadFromFile(pngPath, RasterFormat.RGBA8);
    if (!bmp) throw new Error('读不回结果图：' + pngPath);
    const def = ImageNodeDefinition.create(RasterFormat.RGBA8);
    def.userDescription = encodeDescription(recipe);
    def.bitmap = bmp;
    doc.addNode(def, null, undefined, false);
    return out;
}

// ---- 对话框 ---------------------------------------------------------------
function isOk(result) {
    return (result && result.value !== undefined ? result.value : result) === DialogResult.Ok.value;
}
function paramItems(plugin, p) {
    if (plugin.kind === 'filter' && p.key === 'filter') return fxStyleNames(p.items || []);
    return p.items || [];
}
function addParams(group, plugin, initial) {
    const controls = {};
    for (const p of plugin.params || []) {
        const init = (initial && initial[p.key] !== undefined) ? initial[p.key] : p.def;
        if (p.type === 'combo') {
            const comboItems = paramItems(plugin, p);
            let initIdx = comboItems.indexOf(init);
            if (initIdx < 0) initIdx = 0;
            controls[p.key] = group.addComboBox(p.label, comboItems, initIdx);
        } else if (p.type === 'number') {
            controls[p.key] = group
                .addUnitValueEditor(p.label, UnitType.Number, UnitType.Number, init, p.min, p.max)
                .setShowPopupSlider(true)
                .setPrecision(0);
        }
    }
    return controls;
}
function readValues(plugin, controls) {
    const values = {};
    for (const p of plugin.params || []) {
        const c = controls[p.key];
        if (!c) continue;
        if (p.type === 'number') values[p.key] = Number(c.value);
        else if (p.type === 'combo') { const arr = paramItems(plugin, p); const si = c.selectedIndex; values[p.key] = (si >= 0 && si < arr.length) ? arr[si] : p.def; }
        else values[p.key] = c.value;
    }
    return values;
}
function paramDialog(plugin, initial, title) {
    const dlg = Dialog.create(title);
    const col = dlg.addColumn();
    const about = col.addGroup('说明');
    about.addStaticText('插件', plugin.name + '  v' + plugin.version);
    about.addStaticText('做什么', plugin.about || '');
    about.addStaticText('结果', '新建一个效果图层（原图层保留；可随时重跑本脚本重调）');
    const g = col.addGroup('参数');
    const controls = addParams(g, plugin, initial);
    if (!isOk(dlg.runModal())) return null;
    return readValues(plugin, controls);
}

// ---- 两条路径：新建 / 重调已有配方 ---------------------------------------
function newEffectFlow(doc, plugins) {
    const list = plugins.filter(function (p) { return p.available !== false && p.enabled; });
    if (list.length === 0) { app.alert('没有已启用的插件。到 Affinity 插件管理器（悬浮钮）把要用的插件启用。'); return; }
    const names = list.map(function (p) { return p.name; });
    const pick = Dialog.create('Affinity 原生效果 · 选择插件');
    const pcol = pick.addColumn();
    const pst = pcol.addGroup('状态');
    pst.addStaticText('已启用', list.length + ' 个（在管理器里启停）');
    const pg = pcol.addGroup('插件');
    pick.item = pg.addComboBox('要运行', names, names[0]);
    if (!isOk(pick.runModal())) return;
    let chosen = list[0];
    const pickIdx = pick.item.selectedIndex;
    if (pickIdx >= 0 && pickIdx < list.length) chosen = list[pickIdx];
    let px;
    try { px = readSelectedPixels(doc); } catch (e) { app.alert(String(e && e.message ? e.message : e)); return; }
    const values = paramDialog(chosen, null, 'Affinity 原生效果 · ' + chosen.name);
    if (!values) return;
    try {
        const srcPath = newSourcePath();
        writeRaw(srcPath, px.u8);
        const recipe = {
            v: RECIPE_VERSION, plugin: chosen.id, name: chosen.name || '', kind: chosen.kind || '',
            params: values, src: srcPath, w: px.width, h: px.height, fmt: px.fmt, ts: Date.now()
        };
        const out = applyRecipe(recipe);
        addResultLayer(doc, out, recipe);
        app.alert('完成：' + describeRecipe(recipe) + '\n新效果图层已插入（原图层保留）。\n选中新图层再跑本脚本，就能随时重调。');
    } catch (e) { app.alert('执行失败：' + (e && e.message ? e.message : String(e))); }
}
function readjustFlow(doc, node, recipe, plugins) {
    let plugin = null;
    for (const p of plugins) if (p.id === recipe.plugin) { plugin = p; break; }
    if (!plugin) { app.alert('找不到这个插件了：' + recipe.plugin); return; }
    const values = paramDialog(plugin, recipe.params, '重调 ' + describeRecipe(recipe));
    if (!values) return;
    try {
        const next = Object.assign({}, recipe, { params: values, ts: Date.now() });
        const out = applyRecipe(next);
        addResultLayer(doc, out, next);
        try { node.delete(); } catch (e) { app.alert('新层已加，但旧层没删掉：' + String(e && e.message ? e.message : e)); }
        app.alert('已更新：' + describeRecipe(next) + '\n旧效果层已被新层顶替。可继续重调。');
    } catch (e) { app.alert('重调失败：' + (e && e.message ? e.message : String(e))); }
}

function main() {
    const doc = Document.current;
    if (!doc) { app.alert('请先打开一个文档'); return; }
    const info = ping();
    if (!info) { app.alert('效果后端未连接：先在 Affinity 插件管理器底栏确认 effect-server 在跑（绿点）'); return; }
    const plugins = loadPlugins();
    const sel = doc.selection ? doc.selection.firstNode : null;
    const selRecipe = sel ? parseRecipe(sel.userDescription) : null;

    const choose = Dialog.create('Affinity 原生效果');
    const col = choose.addColumn();
    const st = col.addGroup('状态');
    st.addStaticText('后端', 'affinity-effect-server v' + info.version);
    st.addStaticText('已启用插件', plugins.filter(function (p) { return p.available !== false && p.enabled; }).length + ' / ' + plugins.length);
    st.addStaticText('当前选中', sel ? (selRecipe ? '已有可重调效果：' + describeRecipe(selRecipe) : '选中图层（可新建效果）') : '没有选中图层');

    if (selRecipe) {
        const g = col.addGroup('模式');
        choose.mode = g.addButtonSet('要做什么', ['重调这个效果', '新建效果'], '重调这个效果');
        if (!isOk(choose.runModal())) return;
        const modeIdx = choose.mode.selectedIndex;
        if (modeIdx === 1) newEffectFlow(doc, plugins);
        else readjustFlow(doc, sel, selRecipe, plugins);
    } else {
        const g = col.addGroup('模式');
        choose.go = g.addButtonSet('要做什么', ['新建效果'], '新建效果');
        if (!isOk(choose.runModal())) return;
        newEffectFlow(doc, plugins);
    }
}

module.exports.main = main;
module.exports._internals = { parseRecipe: parseRecipe, encodeDescription: encodeDescription, describeRecipe: describeRecipe, buildRequestUrl: buildRequestUrl };

// Affinity 脚本是脚本引擎直接执行文件顶层代码（样例脚本即顶层调用），
// 不会去调用 module.exports.main —— 缺这一行，点脚本库条目什么都不会发生。
try { main(); } catch (err) { try { app.alert(String(err && err.message ? err.message : err), 'Affinity 原生效果'); } catch (e) { console.log(String(err)); } }
