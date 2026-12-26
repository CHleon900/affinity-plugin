/*
 * affinity-daemon.js — M3.5 点火：常驻轮询的「邮件员」
 *
 * 背景：Affinity 的脚本引擎没有「让外部程序调用脚本」的入口（MCP 在 CN 3.3.1 被隐藏）。
 * 所以唯一点火动作是：用户在「窗口 ▸ 脚本 ▸ 脚本库」里手动运行本脚本一次。
 * 本脚本用 JSLib 的 setInterval 常驻，每 150ms 向本机 effect-server 的 daemon 邮箱取一件差事：
 *   管理器 POST /v1/daemon/send {cmd,args} → 本脚本 GET /v1/daemon/poll 取走 → 执行 → GET /v1/daemon/ack 回执
 * 目前支持：noop（心跳）/ ping（报当前文档）/ fx（对选中图层做一次效果，走和 affinity-plugins.js 同一条像素通道）。
 * 再次运行本脚本 = 停掉旧计时器再起一个新的（防多重常驻）。
 */
'use strict';

const { app } = require('/application.js');
const { Document } = require('/document.js');
const { ImageNodeDefinition, RasterNodeDefinition, ContainerNodeDefinition } = require('/nodes.js');
const { AddChildNodesCommandBuilder, CompoundCommandBuilder, DocumentCommand, InsertionMode } = require('/commands.js');
const { Selection } = require('/selections.js');
const { Bitmap, RasterFormat } = require('/rasterobject.js');
const { File, FileSystemApi } = require('/fs.js');
const { HttpRequest, RequestMethod } = require('/network.js');
const { setInterval, Timer } = require('/timers.js');
const { PixelReaderWriterRGBA8 } = require('/pixelaccessor.js');
const { Transform, Point } = require('/geometry.js');
const { ArtTextNodeDefinition } = require('/nodes.js');
const { StoryBuilder } = require('/storybuilder.js');
const { StoryDelta } = require('/storydelta.js');
const { GlyphAttDoubleType } = require('/glyphatts.js');

const CONFIG_PATH = "D:\\02-Projects\\dshplace\\affinity-plugin\\plugin\\config\\plugins.json";
// 脚本宿主的文件权限可能只覆盖桌面（MCP execute_script 下实测：项目目录 PERMISSION_DENIED），
// 因此工作目录要在启动时探一次可用性，不可用就退回桌面。
let WORKDIR = "D:\\02-Projects\\dshplace\\affinity-plugin\\_work\\native";
const WORKDIR_FALLBACK = "C:/Users/CL/Desktop/aff_work";
const TIMEOUT_SEC = 30;
const POLL_MS = 150;
const SCRIPT_ID = 'affinity-daemon@1.0.0';
const RECIPE_TAG = 'affinityFx:';
const RECIPE_VERSION = 1;

function readEndpoint() {
    try {
        const p = CONFIG_PATH.replace(/plugins\.json$/, 'endpoint.json');
        const o = JSON.parse(File.readAll(p).toString('utf8'));
        if (o && o.port) return 'http://127.0.0.1:' + o.port;
    } catch (e) {}
    return null;
}
let SERVER = readEndpoint() || 'http://127.0.0.1:8800';

// 端口解析兜底：脚本读 endpoint.json 可能被文件权限拦（PERMISSION_DENIED），
// 而 8799 在本机可能被别的项目占用，所以逐个探 /v1/daemon/state 认领真正的后端。
function probeServer(base) {
    try {
        const st = getJson(base + '/v1/daemon/state', 2);
        return !!(st && st.ok === true);
    } catch (e) { return false; }
}
function resolveServer() {
    const seen = {};
    const cands = [];
    function add(b) { if (b && !seen[b]) { seen[b] = 1; cands.push(b); } }
    try { add(readEndpoint()); } catch (e) {}
    for (let port = 8800; port <= 8816; port++) add('http://127.0.0.1:' + port);
    add('http://127.0.0.1:8799');
    for (let i = 0; i < cands.length; i++) if (probeServer(cands[i])) return cands[i];
    return 'http://127.0.0.1:8800';
}
function ensureWorkdir() {
    const cands = [WORKDIR, WORKDIR_FALLBACK];
    for (let i = 0; i < cands.length; i++) {
        try {
            const probe = cands[i] + '\\_probe.raw';
            ensureDir(probe);
            const f = File.create(probe, 'wb');
            try { f.write(new Uint8Array([0]), 1); } finally { f.close(); }
            WORKDIR = cands[i];
            return WORKDIR;
        } catch (e) {}
    }
    return WORKDIR;
}

function getJson(url, timeoutSec) {
    const req = HttpRequest.create(url, RequestMethod.Get);
    req.setTimeoutInSec(timeoutSec || TIMEOUT_SEC);
    const res = req.do();
    const content = res && res.response ? res.response.content : '';
    try { return JSON.parse(content); } catch (e) { throw new Error('non-JSON: ' + String(content).slice(0, 200)); }
}
function getJsonOk(url) {
    const p = getJson(url);
    if (!p || p.ok !== true) throw new Error('server error: ' + ((p && p.error) || 'not ok'));
    return p;
}

// ---- 像素通道（与 affinity-plugins.js 同一套：raw in → PNG out → addNode） ----
function ensureDir(path) {
    const dir = path.replace(/[\\/][^\\/]+$/, '');
    try { FileSystemApi.createDirectories(dir); } catch (e) {}
}
function writeRaw(path, u8) {
    ensureDir(path);
    const f = File.create(path, 'wb');
    try { f.write(u8, u8.length); } finally { f.close(); }
}
function rawFmt(width, height, bytes) {
    const px = width * height;
    if (bytes === px * 4) return 'rgba';
    if (bytes === px * 3) return 'rgb';
    if (bytes === px) return 'gray';
    throw new Error('unexpected pixel buffer: ' + bytes + ' bytes for ' + width + 'x' + height);
}
function readSelectedPixels(doc) {
    const node = doc.selection ? doc.selection.firstNode : null;
    if (!node) throw new Error('请先选中一个像素图层');
    const ri = node.rasterInterface;
    if (!ri) throw new Error('选中的图层没有栅格像素');
    const width = ri.width;
    const height = ri.height;
    const u8 = new Uint8Array(ri.createCompatibleBuffer(true).buffer);
    return { width: width, height: height, u8: u8, fmt: rawFmt(width, height, u8.length) };
}
// Affinity 的 rasterInterface 缓冲区总是整张画布尺寸，图层比画布小时四周全是透明填充；
// 直接按画布尺寸生成 ASCII 会把内容挤到左上角几格。按图层实际包围盒裁掉填充再算。
function cropPixelsToBox(px, box) {
    const bpp = px.u8.length / (px.width * px.height);
    const x0 = Math.max(0, Math.min(px.width - 1, Math.round(box.x || 0)));
    const y0 = Math.max(0, Math.min(px.height - 1, Math.round(box.y || 0)));
    const x1 = Math.max(x0 + 1, Math.min(px.width, Math.round((box.x || 0) + (box.width || px.width))));
    const y1 = Math.max(y0 + 1, Math.min(px.height, Math.round((box.y || 0) + (box.height || px.height))));
    const w = x1 - x0, h = y1 - y0;
    if (w === px.width && h === px.height && x0 === 0 && y0 === 0) return px;
    const out = new Uint8Array(w * h * bpp);
    for (let y = 0; y < h; y++) {
        const src = ((y0 + y) * px.width + x0) * bpp;
        out.set(px.u8.subarray(src, src + w * bpp), y * w * bpp);
    }
    return { width: w, height: h, u8: out, fmt: px.fmt };
}
function newSourcePath() {
    return WORKDIR + '\\src_' + Date.now() + '_' + Math.floor(Math.random() * 1000000) + '.raw';
}
function newOutPath() {
    return WORKDIR + '\\out_' + Date.now() + '_' + Math.floor(Math.random() * 1000000) + '.png';
}
function describeRecipe(r) {
    if (!r || !r.params) return '效果';
    const p = r.params;
    if (r.plugin === 'fx.filters') return 'fx·' + (p.filter || '?') + '·' + p.intensity + '%·' + (p.scale || 'down');
    return r.plugin;
}
function encodeDescription(recipe) {
    return describeRecipe(recipe) + ' | ' + RECIPE_TAG + JSON.stringify(recipe);
}
function buildRequestUrl(recipe, outPath) {
    const q = [
        'in=' + encodeURIComponent(recipe.src),
        'out=' + encodeURIComponent(outPath),
        'w=' + recipe.w,
        'h=' + recipe.h,
        'fmt=' + recipe.fmt,
    ].join('&');
    const p = recipe.params || {};
    const spec = JSON.stringify({ intensity: Number(p.intensity) / 100 });
    return SERVER + '/v1/file/fx/style?' + q + '&name=' + encodeURIComponent(p.filter || 'watercolor') +
        '&spec=' + encodeURIComponent(spec) + '&ppm=11.811&scale=' + encodeURIComponent(p.scale || 'down');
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

// ---- 指令 -----------------------------------------------------------------
let lastId = 0;
let serverInstance = '';
let ticks = 0;
let timerHandle = null;
let lastError = '';

function describeDoc() {
    try {
        const doc = Document.current;
        if (!doc) return { doc: null, ticks: ticks, lastError: lastError };
        const sel = doc.selection ? doc.selection.firstNode : null;
        return { doc: String(doc.name || doc.title || '(unnamed)'), hasSelection: !!sel, ticks: ticks, lastError: lastError };
    } catch (e) { return { error: String(e && e.message ? e.message : e) }; }
}

function doFx(args) {
    const doc = Document.current;
    if (!doc) return { ok: false, note: '没有打开的文档' };
    const px = readSelectedPixels(doc);
    const srcPath = newSourcePath();
    writeRaw(srcPath, px.u8);
    const recipe = {
        v: RECIPE_VERSION, plugin: 'fx.filters', name: String(args.name || args.filter || 'fx'), kind: 'filter',
        params: {
            filter: String(args.filter || 'watercolor'),
            intensity: Number(args.intensity == null ? 60 : args.intensity),
            scale: String(args.scale || 'down'),
        },
        src: srcPath, w: px.width, h: px.height, fmt: px.fmt, ts: Date.now(),
    };
    const out = getJsonOk(buildRequestUrl(recipe, newOutPath()));
    addResultLayer(doc, out, recipe);
    return { ok: true, note: 'fx ' + describeRecipe(recipe), result: { out: out && out.out, desc: describeRecipe(recipe) } };
}

function doSelect(args) {
    const doc = Document.current;
    if (!doc) return { ok: false, note: '没有打开的文档' };
    const all = [];
    for (const n of doc.layers) all.push(n);
    if (!all.length) return { ok: false, note: '文档里没有图层' };
    const idx = args && args.index != null ? Number(args.index) : 0;
    const node = all[idx] || all[0];
    doc.selection = [node];
    let has = false;
    try { has = !!doc.selection.firstNode; } catch (e) {}
    return { ok: true, note: '已选中图层 #' + idx + ' (共 ' + all.length + ' 个)', result: { layers: all.length, hasSelection: has } };
}

function doLayers() {
    const doc = Document.current;
    if (!doc) return { ok: false, note: '没有打开的文档' };
    const out = [];
    let i = 0;
    for (const n of doc.layers) {
        let desc = '', ud = '';
        try { desc = String(n.description || ''); } catch (e) {}
        try { ud = String(n.userDescription || ''); } catch (e) {}
        out.push({ i: i, desc: desc.slice(0, 200), userDescription: ud.slice(0, 300) });
        i++;
    }
    return { ok: true, note: '共 ' + i + ' 个图层', result: { layers: out } };
}

// ---- Gate A: 非破坏性效果层原型（1 个滤镜 halftone.dot；先建后 8 条验收） --------
let gateAState = null;

function gateAHash(u8) {
    let h = 2166136261 >>> 0;
    let sum = 0;
    for (let i = 0; i < u8.length; i++) { h ^= u8[i]; h = Math.imul(h, 16777619) >>> 0; sum = (sum + u8[i]) >>> 0; }
    return ('00000000' + h.toString(16)).slice(-8) + ':' + ('00000000' + sum.toString(16)).slice(-8) + ':' + u8.length;
}

function gateARead(node) {
    const ri = node.rasterInterface;
    if (!ri) throw new Error('node has no rasterInterface');
    const u = new Uint8Array(ri.createCompatibleBuffer(true).buffer);
    return { w: ri.width, h: ri.height, len: u.length, fmt: rawFmt(ri.width, ri.height, u.length), hash: gateAHash(u) };
}

function gateAInfo(n) {
    const o = { desc: String(n.description || '').slice(0, 120), ud: String(n.userDescription || '').slice(0, 500) };
    try { o.isContainerNode = !!n.isContainerNode; } catch (e) {}
    try { o.isGroupNode = !!n.isGroupNode; } catch (e) {}
    try { o.isImageNode = !!n.isImageNode; } catch (e) {}
    try { o.isRasterNode = !!n.isRasterNode; } catch (e) {}
    try { o.tag = String(n[Symbol.toStringTag] || ''); } catch (e) {}
    try {
        const arr = [];
        for (const c of n.children) arr.push(gateAInfo(c));
        o.childCount = arr.length; o.children = arr.slice(0, 6);
    } catch (e) { o.childErr = String(e && e.message ? e.message : e); }
    return o;
}

function gateASnap(doc) {
    const arr = []; let i = 0;
    for (const n of doc.layers) { const o = gateAInfo(n); o.i = i; arr.push(o); i++; }
    return { count: i, layers: arr };
}

function gateAFindGroup(doc) {
    let found = null;
    for (const n of doc.layers) {
        const ud = String(n.userDescription || '');
        if (ud.charAt(0) === '{') {
            try { const r = JSON.parse(ud); if (r && r.kind === 'affinityFx') found = { node: n, recipe: r, text: ud }; } catch (e) {}
        }
    }
    return found;
}

function gateAChildList(g) { const arr = []; try { for (const c of g.children) arr.push(c); } catch (e) {} return arr; }

function gateABuild(args) {
    const A = args || {};
    const doc = Document.current; if (!doc) return { ok: false, note: 'no doc' };
    const arr = []; for (const n of doc.layers) arr.push(n);
    const si = A.sourceIndex != null ? Number(A.sourceIndex) : 0;
    const src = arr[si]; if (!src) return { ok: false, note: 'no source layer at index ' + si };
    const s0 = gateARead(src);
    const raw = new Uint8Array(src.rasterInterface.createCompatibleBuffer(true).buffer);
    const srcPath = newSourcePath(); writeRaw(srcPath, raw);
    const params = A.params || { spacing_mm: 1.6, angle: 45 };
    const outPath = newOutPath();
    const url = SERVER + '/v1/file/fx/halftone?kind=dot&in=' + encodeURIComponent(srcPath) + '&out=' + encodeURIComponent(outPath) + '&w=' + s0.w + '&h=' + s0.h + '&fmt=' + s0.fmt + '&params=' + encodeURIComponent(JSON.stringify(params));
    const o = getJsonOk(url);
    const bmp = Bitmap.loadFromFile(o.out, RasterFormat.RGBA8);
    if (!bmp) throw new Error('cannot load result png: ' + o.out);
    const srcName = String(src.description || src.userDescription || ('layer' + si)).slice(0, 80);
    const groupName = '效果组 · AFX·halftone.dot·1';
    const recipe = { kind: 'affinityFx', params: params, source: { name: srcName, index: si } };
    const gd = ContainerNodeDefinition.create(groupName); gd.userDescription = JSON.stringify(recipe);
    const rd = RasterNodeDefinition.create(RasterFormat.RGBA8); rd.userDescription = 'AFX·结果·1'; rd.bitmap = bmp;
    const beforeCount = arr.length;
    try { doc.selection = [src]; } catch (e) {}
    const b1 = AddChildNodesCommandBuilder.create(); b1.addNode(gd); const c1 = b1.createCommand(true);
    const b2 = AddChildNodesCommandBuilder.create(); b2.addRasterNode(rd); const c2 = b2.createCommand(false);
    const comp = CompoundCommandBuilder.create().addCommand(c1).addCommand(c2).createCommand();
    doc.executeCommand(comp, false);
    const snapAfter = gateASnap(doc);
    const f2 = gateAFindGroup(doc);
    const ch = f2 ? gateAChildList(f2.node) : [];
    let chHash = ''; try { chHash = gateARead(ch[0]).hash; } catch (e) {}
    const s1 = gateARead(src);
    gateAState = { sourceIndex: si, sourceHash: s0.hash, resultHash: chHash, afterBuildCount: snapAfter.count, groupName: groupName, filter: 'halftone.dot' };
    try { doc.selection = [src]; } catch (e) {}
    return { ok: true, note: 'gateA build done', result: { beforeCount: beforeCount, afterCount: snapAfter.count, sourceBefore: s0, sourceAfter: s1, sourceUnchanged: s0.hash === s1.hash, groupFound: !!f2, groupRecipe: f2 ? f2.recipe : null, childCount: ch.length, childInfo: ch.map(gateAInfo), resultHash: chHash, layers: snapAfter.layers } };
}

function histInfo(doc) {
    try { const h = doc.history; return String(h.position) + '/' + String(h.size) + '/' + String(h.undoDescription || ''); }
    catch (e) { return 'ERR ' + String(e && e.message ? e.message : e); }
}
function gateAReparam(args) {
    const A = args || {};
    const doc = Document.current; if (!doc) return { ok: false, note: 'no doc' };
    const f = gateAFindGroup(doc); if (!f) return { ok: false, note: 'no gateA group' };
    const ch = gateAChildList(f.node); if (!ch.length) return { ok: false, note: 'group has no child' };
    const chNode = ch[0];
    const h0 = gateARead(chNode).hash;
    const beforeCount = gateASnap(doc).count;
    const oldRecipe = JSON.parse(String(f.node.userDescription || '{}'));
    const nrecipe = JSON.parse(String(f.node.userDescription || '{}'));
    nrecipe.params = A.params || { spacing_mm: 3.2, angle: 20 };
    const shortRecipe = { kind: 'affinityFx', params: nrecipe.params, source: nrecipe.source };
    let descSet = false, descErr = '';
    try { f.node.userDescription = JSON.stringify(shortRecipe); descSet = true; } catch (e) { descErr = String(e && e.message ? e.message : e); }
    if (!descSet) { try { doc.setLayerDescription(JSON.stringify(shortRecipe), f.node, false); descSet = true; } catch (e2) { descErr += ' / ' + String(e2 && e2.message ? e2.message : e2); } }
    const shortLen = JSON.stringify(shortRecipe).length;
    const all = []; for (const n of doc.layers) all.push(n);
    const src = all[nrecipe.source.index];
    if (!src) return { ok: false, note: 'source index missing after reparam' };
    const srcName = String(src.description || src.userDescription || '');
    const sourceMatch = srcName.indexOf(nrecipe.source.name) >= 0;
    const s0 = gateARead(src);
    const raw = new Uint8Array(src.rasterInterface.createCompatibleBuffer(true).buffer);
    const srcPath = newSourcePath(); writeRaw(srcPath, raw);
    const outPath = newOutPath();
    const url = SERVER + '/v1/file/fx/halftone?kind=dot&in=' + encodeURIComponent(srcPath) + '&out=' + encodeURIComponent(outPath) + '&w=' + s0.w + '&h=' + s0.h + '&fmt=' + s0.fmt + '&params=' + encodeURIComponent(JSON.stringify(nrecipe.params));
    const o = getJsonOk(url);
    const bmp = Bitmap.loadFromFile(o.out, RasterFormat.RGBA8);
    if (!bmp) throw new Error('cannot load reparam png');
    const hBefore = histInfo(doc);
    let setSel = '', execRet = '';
    try { doc.selection = [chNode]; setSel = 'ok'; } catch (e) { setSel = 'ERR ' + String(e && e.message ? e.message : e); }
    const sel = Selection.create(doc, chNode);
    const cmd = DocumentCommand.createReplaceBitmap(sel, bmp);
    try { const rr = doc.executeCommand(cmd, false); execRet = (rr === undefined ? 'undefined' : String(rr)); } catch (e) { execRet = 'ERR ' + String(e && e.message ? e.message : e); }
    const f2 = gateAFindGroup(doc); const ch2 = f2 ? gateAChildList(f2.node) : [];
    let h1 = ''; try { h1 = gateARead(ch2[0]).hash; } catch (e) {}
    const hAfter = histInfo(doc);
    const diag = { setSel: setSel, execRet: execRet, histBefore: hBefore, histAfter: hAfter, freshChildCount: ch2.length };

    let alt = null;
    if (h1 === h0) {
        alt = {};
        try {
            const b2 = chNode.rasterInterface.createCompatibleBitmap(true);
            const r1 = PixelReaderWriterRGBA8.create(bmp);
            const r2 = PixelReaderWriterRGBA8.create(b2);
            let n = bmp.width * bmp.height;
            for (let i = 0; i < n; i++) { const x = i % bmp.width, y = (i / bmp.width) | 0; r2.writePixel(x, y, r1.readPixel(x, y)); }
            alt.copied = n;
            const sel2 = Selection.create(doc, chNode);
            const cmd2 = DocumentCommand.createReplaceBitmap(sel2, b2);
            const rr2 = doc.executeCommand(cmd2, false);
            alt.execRet2 = (rr2 === undefined ? 'undefined' : String(rr2));
            const f3 = gateAFindGroup(doc); const ch3 = f3 ? gateAChildList(f3.node) : [];
            alt.h2 = ch3.length ? gateARead(ch3[0]).hash : '';
            alt.changed2 = alt.h2 !== h0;
            alt.histAfter2 = histInfo(doc);
        } catch (e) { alt.err = String(e && e.message ? e.message : e); }
    }
    const snap = gateASnap(doc);
    const finalH = h1 !== h0 ? h1 : (alt && alt.h2 ? alt.h2 : h1);
    if (gateAState) gateAState.resultHash = finalH;
    return { ok: true, note: 'gateA reparam done', result: { beforeHash: h0, afterHash: h1, changed: h0 !== h1, beforeCount: beforeCount, afterCount: snap.count, sameCount: beforeCount === snap.count, oldParams: oldRecipe.params, newParams: nrecipe.params, descSet: descSet, descErr: descErr, sourceMatch: sourceMatch, childCountAfter: gateAChildList(f.node).length, diag: diag, alt: alt, shortLen: shortLen } };
}

function gateADeleteGroup() {
    const doc = Document.current; if (!doc) return { ok: false, note: 'no doc' };
    const f = gateAFindGroup(doc); if (!f) return { ok: false, note: 'no gateA group' };
    const beforeCount = gateASnap(doc).count;
    try { doc.selection = [f.node]; } catch (e) {}
    doc.executeCommand(DocumentCommand.createDeleteSelection(doc.selection, false), false);
    const snap = gateASnap(doc);
    const all = []; for (const n of doc.layers) all.push(n);
    const si = gateAState ? gateAState.sourceIndex : 0;
    let h = ''; try { h = gateARead(all[si]).hash; } catch (e) {}
    const base = gateAState ? gateAState.sourceHash : null;
    return { ok: true, note: 'gateA delete group done', result: { beforeCount: beforeCount, afterCount: snap.count, hasGroup: !!gateAFindGroup(doc), sourceHash: h, baseline: base, restored: h === base, resultHash: gateAResultHash(doc), layers: snap.layers } };
}

function gateAUndoRedo(which) {
    const doc = Document.current; if (!doc) return { ok: false, note: 'no doc' };
    let hist = null; try { hist = { canUndo: doc.canUndo, canRedo: doc.canRedo, undoDescription: doc.undoDescription, redoDescription: doc.redoDescription, size: doc.history ? doc.history.size : null, position: doc.history ? doc.history.position : null }; } catch (e) { hist = { err: String(e && e.message ? e.message : e) }; }
    if (which === 'undo') doc.undo(); else doc.redo();
    const snap = gateASnap(doc); const f = gateAFindGroup(doc);
    let h = ''; try { const a = []; for (const n of doc.layers) a.push(n); h = gateARead(a[gateAState ? gateAState.sourceIndex : 0]).hash; } catch (e) {}
    return { ok: true, note: 'gateA ' + which + ' done', result: { historyBefore: hist, count: snap.count, hasGroup: !!f, sourceHash: h, baseline: gateAState ? gateAState.sourceHash : null, resultHash: gateAResultHash(doc), layers: snap.layers } };
}

function gateASaveReload(args) {
    const A = args || {};
    const doc = Document.current; if (!doc) return { ok: false, note: 'no doc' };
    const path = A.path || (WORKDIR + '\\gateA_roundtrip.afphoto');
    try { doc.saveAs(path); } catch (e) { return { ok: false, note: 'saveAs failed: ' + String(e && e.message ? e.message : e) }; }
    let d2 = null;
    try { d2 = Document.load(path); } catch (e) { return { ok: false, note: 'Document.load failed: ' + String(e && e.message ? e.message : e) }; }
    if (!d2) return { ok: false, note: 'Document.load returned null: ' + path };
    const snap2 = gateASnap(d2); const f2 = gateAFindGroup(d2);
    const cc = f2 ? gateAChildList(f2.node) : [];
    const out = { ok: true, note: 'gateA save+reload', result: { path: path, loaded: true, docPath: String(doc.path || ''), count: snap2.count, hasGroup: !!f2, recipe: f2 ? f2.recipe : null, childCount: cc.length, resultHash: gateAResultHash(d2), layers: snap2.layers } };
    try { d2.close(); } catch (e) {}
    return out;
}

function gateAResultHash(doc) { try { const f = gateAFindGroup(doc); if (!f) return ''; const cc = gateAChildList(f.node); if (!cc[0]) return ''; return gateARead(cc[0]).hash; } catch (e) { return ''; } }
function gateAStatus() {
    const doc = Document.current; if (!doc) return { ok: false, note: 'no doc' };
    const snap = gateASnap(doc); const f = gateAFindGroup(doc);
    let pth = '', title = '';
    try { pth = String(doc.path || ''); } catch (e) {}
    try { title = String(doc.name || doc.title || ''); } catch (e) {}
    return { ok: true, note: 'gateA status', result: { title: title, path: pth, count: snap.count, hasGroup: !!f, recipe: f ? f.recipe : null, gateAState: gateAState, hist: histInfo(doc), resultHash: gateAResultHash(doc), layers: snap.layers } };
}

function doGateA(args) {
    const a = args || {}; const action = String(a.action || 'status');
    try {
        if (action === 'status') return gateAStatus();
        if (action === 'build') return gateABuild(a);
        if (action === 'reparam') return gateAReparam(a);
        if (action === 'delete') return gateADeleteGroup();
        if (action === 'undo') return gateAUndoRedo('undo');
        if (action === 'redo') return gateAUndoRedo('redo');
        if (action === 'save') return gateASaveReload(a);
        if (action === 'open') { const pth = String(a.path || ''); let d = null; try { d = Document.load(pth); } catch (e) { return { ok: false, note: 'open failed: ' + String(e && e.message ? e.message : e) }; } if (!d) return { ok: false, note: 'Document.load returned null' }; const sn = gateASnap(d); return { ok: true, note: 'gateA open', result: { path: pth, count: sn.count, hasGroup: !!gateAFindGroup(d), recipe: gateAFindGroup(d) ? gateAFindGroup(d).recipe : null, resultHash: gateAResultHash(d), currentAfter: !!Document.current, layers: sn.layers } }; }
        if (action === 'reset') { const d0 = Document.current; if (!d0) return { ok: false, note: 'no doc' }; let dn = 0; try { while (d0.canUndo && dn < 300) { d0.undo(); dn++; } } catch (e) {} const sn = gateASnap(d0); return { ok: true, note: 'gateA reset undo ' + dn, result: { undos: dn, count: sn.count, hist: histInfo(d0), layers: sn.layers } }; }
        return { ok: false, note: 'unknown gateA action: ' + action };
    } catch (e) { return { ok: false, note: String(e && e.message ? e.message : e) }; }
}

// ---- Gate C: 原生 Live Filter 直通（A 类地基） ---------------------------------
function countAll(doc) { let i = 0; for (const n of doc.layers) i++; return i; }

function cInfo(n, depth) {
    const o = { desc: String(n.description || '').slice(0, 80), ud: String(n.userDescription || '').slice(0, 120) };
    try { o.tag = String(n[Symbol.toStringTag] || ''); } catch (e) {}
    const flags = ['isFilterRasterNode', 'isAdjustmentRasterNode', 'isRasterNode', 'isImageNode', 'isGroupNode', 'isContainerNode'];
    for (let i = 0; i < flags.length; i++) { const k = flags[i]; try { if (n[k]) o[k] = true; } catch (e) {} }
    if (o.isFilterRasterNode) {
        try {
            const pm = n.parameters;
            o.params = {};
            const probe = ['radius', 'intensity', 'tolerance', 'amount', 'strength', 'blurRadius', 'sigma', 'preserveAlpha'];
            for (let i = 0; i < probe.length; i++) { const key = probe[i]; try { const v = pm[key]; if (v !== undefined && v !== null) o.params[key] = v; } catch (e) {} }
        } catch (e) { o.paramErr = String(e && e.message ? e.message : e); }
    }
    if (depth < 3) {
        try { const ch = []; for (const c of n.children) ch.push(cInfo(c, depth + 1)); if (ch.length) o.children = ch; } catch (e) { o.childErr = String(e && e.message ? e.message : e); }
    }
    return o;
}

function findFilterNode(node, depth) {
    if (!node || depth > 4) return null;
    try { if (node.isFilterRasterNode) return node; } catch (e) {}
    try { for (const c of node.children) { const r = findFilterNode(c, depth + 1); if (r) return r; } } catch (e) {}
    return null;
}

function layerAt(doc, index) {
    const arr = []; for (const n of doc.layers) arr.push(n);
    if (index != null) return arr[Number(index)] || null;
    try { if (doc.selection && doc.selection.firstNode) return doc.selection.firstNode; } catch (e) {}
    return arr[0] || null;
}

function doGateC(args) {
    const a = args || {};
    const action = String(a.action || 'build');
    const doc = Document.current;
    if (!doc) return { ok: false, note: '没有打开的文档' };
    try {
        if (action === 'build') {
            const N = require('/nodes.js');
            const filter = String(a.filter || 'GaussianBlur');
            const P = N[filter + 'FilterParameters'];
            const D = N[filter + 'FilterRasterNodeDefinition'];
            if (!P || !D) return { ok: false, note: 'nodes.js 里没有这个滤镜: ' + filter };
            const target = layerAt(doc, a.index);
            if (!target) return { ok: false, note: '找不到目标图层' };
            const kv = a.params || { radius: Number(a.radius == null ? 16 : a.radius) };
            const params = P.create();
            const setLog = [];
            for (const k in kv) { try { params[k] = kv[k]; setLog.push(k + '=' + params[k]); } catch (e) { setLog.push(k + ' ERR ' + String(e && e.message ? e.message : e)); } }
            const def = D.create(params);
            const before = countAll(doc);
            const t0 = Date.now();
            try { doc.selection = [target]; } catch (e) {}
            const b = AddChildNodesCommandBuilder.create();
            b.addNode(def);
            const cmd = b.createCommand(true);
            let execRet = '';
            try { const rr = doc.executeCommand(cmd, false); execRet = String(rr); } catch (e) { execRet = 'ERR ' + String(e && e.message ? e.message : e); }
            const ms = Date.now() - t0;
            const after = countAll(doc);
            const fn = findFilterNode(target, 0);
            let readback = null;
            if (fn) { try { readback = cInfo(fn, 0); } catch (e) { readback = { err: String(e && e.message ? e.message : e) }; } }
            return { ok: true, note: 'gateC build', result: { filter: filter, paramsSet: setLog, execRet: execRet, ms: ms, before: before, after: after, target: cInfo(target, 0), filterFound: !!fn, readback: readback, hist: histInfo(doc), layers: gateASnap(doc).layers } };
        }
        if (action === 'status') {
            const target = layerAt(doc, a.index);
            const fn = target ? findFilterNode(target, 0) : null;
            return { ok: true, note: 'gateC status', result: { count: countAll(doc), filterFound: !!fn, readback: fn ? cInfo(fn, 1) : null, hist: histInfo(doc), layers: gateASnap(doc).layers } };
        }
        if (action === 'setparam') {
            const target = layerAt(doc, a.index);
            const fn = target ? findFilterNode(target, 0) : null;
            if (!fn) return { ok: false, note: '目标图层里没有滤镜节点' };
            const kv = a.params || { radius: 40 };
            const log = [];
            const pm = fn.parameters;
            for (const k in kv) { try { pm[k] = kv[k]; log.push(k + '=' + pm[k]); } catch (e) { log.push(k + ' ERR ' + String(e && e.message ? e.message : e)); } }
            return { ok: true, note: 'gateC setparam', result: { set: log, readback: cInfo(fn, 1), hist: histInfo(doc) } };
        }
        if (action === 'undo') { doc.undo(); return { ok: true, note: 'undo', result: { count: countAll(doc), hist: histInfo(doc), layers: gateASnap(doc).layers } }; }
        if (action === 'redo') { doc.redo(); return { ok: true, note: 'redo', result: { count: countAll(doc), hist: histInfo(doc) } }; }
        return { ok: false, note: 'unknown gateC action: ' + action };
    } catch (e) { return { ok: false, note: String(e && e.message ? e.message : e) }; }
}

function doTiming(args) {
    const doc = Document.current;
    if (!doc) return { ok: false, note: '没有打开的文档' };
    try {
        const t0 = Date.now();
        const px = readSelectedPixels(doc);
        const t1 = Date.now();
        const p = newSourcePath();
        writeRaw(p, px.u8);
        const t2 = Date.now();
        return { ok: true, note: 'timing', result: { w: px.width, h: px.height, fmt: px.fmt, mb: Math.round(px.u8.length / 104857.6) / 10, readMs: t1 - t0, writeMs: t2 - t1, path: p } };
    } catch (e) { return { ok: false, note: String(e && e.message ? e.message : e) }; }
}

function doReqFile(args) {
    const a = args || {};
    const p = String(a.path || '');
    if (!p) return { ok: false, note: 'missing path' };
    try {
        const m = require(p);
        const out = m && typeof m.run === 'function' ? m.run(a.args || {}) : { loaded: true, keys: Object.keys(m || {}).slice(0, 20) };
        return { ok: true, note: 'require ok', result: out };
    } catch (e) { return { ok: false, note: 'require failed: ' + String(e && e.message ? e.message : e) }; }
}

const ASCII_RESULT_KEY = 'affinity.ascii.result';
const ASCII_SOURCE_KEY = 'affinity.ascii.source';

// 原版 Menlo 转曲字形管线：让 Affinity 自己把 9 个字符转成平滑矢量轮廓，
// 按真实墨迹面积排序（与原脚本一致），避免本机 8x8 点阵发硬。
function asciiGlyphTemplates(doc, spread, chars, mode, prefix) {
    const add = AddChildNodesCommandBuilder.create();
    add.setInsertionTarget(spread);
    add.setInsertionMode(InsertionMode.Inside_AtFront);
    chars.forEach((c, i) => {
        const sb = StoryBuilder.create().setToArtisticTextDefaultStyle(doc.dpi, doc.format);
        sb.applyGlyphDelta(StoryDelta.createPostscriptName(mode >= 5 ? 'Menlo-Regular' : 'Menlo-Bold'));
        sb.applyGlyphDelta(StoryDelta.createGlyphDouble(GlyphAttDoubleType.Height, 100));
        sb.addText(c);
        const def = ArtTextNodeDefinition.createFromStoryBuilder(new Point(i * 120, 0), sb);
        def.userDescription = prefix + i;
        add.addNode(def);
    });
    doc.executeCommand(add.createCommand(false));
    let templates = spread.children.toArray().filter(n => String(n.userDescription || '').startsWith(prefix));
    if (templates.length !== chars.length) throw new Error('字符轮廓准备失败：' + templates.length + '/' + chars.length);
    doc.executeCommand(DocumentCommand.createConvertToCurves(Selection.create(doc, templates)));
    templates = spread.children.toArray().filter(n => String(n.userDescription || '').startsWith(prefix));
    if (templates.some(n => !n.isPolyCurveNode)) throw new Error('字符转曲失败');
    const glyphs = templates.map(n => {
        const b = n.getSpreadBaseBox();
        const poly = n.curvesInterface.polyPolyCurves.clone().transform(n.baseToSpreadTransform);
        let area = 0;
        for (let y = b.y; y < b.y + b.height; y += 2)
            for (let x = b.x; x < b.x + b.width; x += 2)
                if (poly.containsPoint(new Point(x + 1, y + 1), false, n.curvesInterface.windingOrder, true)) area += 4;
        return {
            char: chars[Number(String(n.userDescription).slice(prefix.length))],
            area: area, box: b,
            curve: n.polyCurve.clone().transform(n.baseToSpreadTransform),
            winding: n.curvesInterface.windingOrder,
        };
    }).sort((a, b) => a.area - b.area);
    doc.executeCommand(DocumentCommand.createDeleteSelection(Selection.create(doc, templates), true));
    return glyphs;
}

function asciiTag(node, key) {
    try { return node && node.hasKey(key) ? node.getValueForKey(key) : null; } catch (e) { return null; }
}
function asciiFindTagged(root, key) {
    const out = [];
    if (!root || !root.children) return out;
    const stack = root.children.toArray().slice();
    while (stack.length) {
        const n = stack.pop();
        if (asciiTag(n, key)) out.push(n);
        if (n.children && n.children.toArray) stack.push(...n.children.toArray());
    }
    return out;
}

// ascii.studio：选中像素图层 → 后端算矢量形状 → 在 Affinity 里建可编辑矢量分组。
// 不碰像素滤镜链，结果带独立 tag，重跑替换旧结果，失败完整回滚。
function doAscii(args) {
    const a = args || {};
    const doc = Document.current;
    if (!doc) return { ok: false, note: '没有打开的文档' };
    const src = doc.selection ? doc.selection.firstNode : null;
    if (!src || !src.rasterInterface) return { ok: false, note: '请先选中一个图片或像素图层' };
    const spread = doc.currentSpread;
    const box = src.getSpreadBaseBox();
    if (!(box.width > 0 && box.height > 0)) return { ok: false, note: '源图层尺寸无效' };
    const initialIds = new Set();
    try { for (const n of spread.children.toArray()) initialIds.add(String(n.nodeId)); } catch (e) {}
    const sourceWasVisible = src.isVisible;
    const oldSel = doc.selection;
    const sourceKey = asciiTag(src, ASCII_SOURCE_KEY) || ('ascii-' + Date.now().toString(36));
    const matched = asciiFindTagged(spread, ASCII_RESULT_KEY).filter(n => {
        let meta = asciiTag(n, ASCII_RESULT_KEY);
        try { meta = JSON.parse(meta); } catch (e) {}
        try { return meta && (meta.sourceKey === sourceKey || String(meta.sourceId) === String(src.nodeId)); }
        catch (e) { return true; }
    });
    const olds = matched;
    let success = false, createdRoot = null;
    try {
        if (!src.isVisible) doc.executeCommand(DocumentCommand.createSetVisibility(Selection.create(doc, src), true));
        const px = readSelectedPixels(doc);
        const cropped = cropPixelsToBox(px, box);
        const rawPath = newSourcePath();
        writeRaw(rawPath, cropped.u8);
        const cfg = a.cfg || a.params || {};
        const q = [
            'in=' + encodeURIComponent(rawPath),
            'out=' + encodeURIComponent(rawPath + '.ascii.json'),
            'w=' + cropped.width, 'h=' + cropped.height, 'fmt=' + encodeURIComponent(cropped.fmt),
            'cfg=' + encodeURIComponent(JSON.stringify(cfg)),
        ].join('&');
        const built = getJsonOk(SERVER + '/v1/ascii/build?' + q, 60);
        const payload = JSON.parse(File.readAll(built.shapes_file).toString('utf8'));
        const meta = payload.meta || {};
        const shapes = payload.shapes || [];
        const glyphPlan = meta.glyphPlan || null;
        if (!shapes.length && !glyphPlan) throw new Error('后端没有输出可见矢量形状');
        const G = require('/geometry.js');
        const { PolyCurve, Curve, CurveBuilder } = G;
        const { Colour } = require('/colours.js');
        const { FillDescriptor } = require('/fills.js');
        const { LineStyleDescriptor } = require('/linestyle.js');
        const { PolyCurveNodeDefinition } = require('/nodes.js');
        const { InsertionMode } = require('/commands.js');
        const X = n => box.x + n * box.width;
        const Y = n => box.y + n * box.height;
        const fills = new Map();
        const fillFor = c => {
            const key = c.join(',');
            if (!fills.has(key)) fills.set(key, FillDescriptor.createSolid(Colour.createRGBA8({
                r: c[0], g: c[1], b: c[2], alpha: 255,
            })));
            return fills.get(key);
        };
        const add = AddChildNodesCommandBuilder.create();
        add.setInsertionTarget(spread);
        add.setInsertionMode(InsertionMode.Inside_AtFront);
        let drawn = 0;
        if (glyphPlan) {
            const glyphs = asciiGlyphTemplates(doc, spread, meta.chars || [], meta.filter,
                'ASCII-TPL-' + Date.now().toString(36) + '-');
            const byChar = Object.create(null);
            glyphs.forEach(g => { byChar[g.char] = g; });
            const maxGW = Math.max.apply(null, glyphs.map(g => g.box.width));
            const maxGH = Math.max.apply(null, glyphs.map(g => g.box.height));
            const minArea = glyphs[0].area, maxArea = glyphs[glyphs.length - 1].area;
            const cw = box.width / Math.max(1, meta.cols), ch = box.height / Math.max(1, meta.rows);
            const dark = meta.style >= 2;
            for (const s of shapes) {
                if (s.k !== 'bg') continue;
                const pc = PolyCurve.create();
                pc.addCurve(Curve.createRectangle({ x: box.x, y: box.y, width: box.width, height: box.height }));
                const def = PolyCurveNodeDefinition.create(pc, fillFor(s.c), null, null, null);
                def.userDescription = 'ASCII · 背景';
                add.addNode(def);
                drawn++;
            }
            for (const p of glyphPlan) {
                let glyph, scaleX, scaleY;
                if (meta.filter === 5) {
                    glyph = byChar[p.lineChar] || glyphs[0];
                    scaleX = scaleY = Math.min(cw * .88 / maxGW, ch * .90 / maxGH);
                } else {
                    const light = p.l;
                    const coverage = dark ? Math.pow(light, .85) : 1 - Math.pow(light, .85);
                    const target = minArea + coverage * (maxArea - minArea);
                    glyph = glyphs.reduce((best, g) => Math.abs(g.area - target) < Math.abs(best.area - target) ? g : best, glyphs[0]);
                    if (glyph.char === '(' || glyph.char === ')') glyph = byChar[(p.col + p.row) % 2 ? '(' : ')'] || glyph;
                    scaleX = cw * .88 / maxGW;
                    scaleY = ch * .86 / maxGH;
                }
                const xf = Transform.createTranslate(box.x + (p.col + .5) * cw, box.y + (p.row + .5) * ch)
                    .multiply(Transform.createScale(scaleX, scaleY))
                    .multiply(Transform.createTranslate(-glyph.box.centre.x, -glyph.box.centre.y));
                const def = PolyCurveNodeDefinition.create(glyph.curve.clone().transform(xf), fillFor(p.c), null, null, null);
                def.userDescription = 'ASCII · ' + glyph.char + ' · ' + String(p.row + 1).padStart(2, '0') + ':' + String(p.col + 1).padStart(2, '0');
                add.addNode(def);
                drawn++;
            }
        } else for (const s of shapes) {
            const pc = PolyCurve.create();
            let lineFill = null;
            let lineStyle = null;
            if (s.k === 'bg') {
                pc.addCurve(Curve.createRectangle({ x: box.x, y: box.y, width: box.width, height: box.height }));
            } else if (s.k === 'p') {
                for (const ring of (s.rings || [])) {
                    if (!ring || ring.length < 3) continue;
                    let b = CurveBuilder.create().beginXY(X(ring[0][0]), Y(ring[0][1]));
                    for (let i = 1; i < ring.length; i++) b.lineToXY(X(ring[i][0]), Y(ring[i][1]));
                    pc.addCurve(b.close().createCurve());
                }
            } else if (s.k === 'l') {
                const pts = s.pts || [];
                for (let i = 0; i < pts.length - 1; i++) {
                    const x0 = X(pts[i][0]), y0 = Y(pts[i][1]);
                    const x1 = X(pts[i + 1][0]), y1 = Y(pts[i + 1][1]);
                    const dx = (x1 - x0) / 3, dy = (y1 - y0) / 3;
                    const b = CurveBuilder.create().beginXY(x0, y0)
                        .addBezierXY(x0 + dx, y0 + dy, x0 + 2 * dx, y0 + 2 * dy, x1, y1);
                    pc.addCurve(b.createCurve());
                }
                lineFill = fillFor(s.c);
                lineStyle = LineStyleDescriptor.createDefault(Math.max(0.2, Math.min(box.width / Math.max(1, payload.meta.cols), box.height / Math.max(1, payload.meta.rows)) * 0.055));
            }
            if (!pc || !String(pc)) continue;
            const def = PolyCurveNodeDefinition.create(pc, lineStyle ? null : fillFor(s.c), lineStyle ? lineFill : null, lineStyle, null);
            def.userDescription = 'ASCII · ' + (s.k === 'bg' ? '背景' : s.k === 'l' ? '轮廓' : '矢量');
            add.addNode(def);
            drawn++;
        }
        if (!drawn) throw new Error('矢量节点准备失败');
        const t0 = Date.now();
        doc.executeCommand(add.createCommand(false));
        const fresh = spread.children.toArray().filter(n => !initialIds.has(String(n.nodeId)));
        const ids = new Set(fresh.map(n => String(n.nodeId)));
        const created = fresh.filter(n => !n.parent || !ids.has(String(n.parent.nodeId)));
        if (created.length !== drawn) throw new Error('生成节点数量异常：' + created.length + '/' + drawn);
        doc.executeCommand(DocumentCommand.createSetWindingMode(Selection.create(doc, created), G.WindingOrder.NonZero));
        doc.executeCommand(DocumentCommand.createGroupNodes(Selection.create(doc, created)));
        const grouped = spread.children.toArray().filter(n => !initialIds.has(String(n.nodeId)));
        createdRoot = grouped.find(n => n.isGroupNode && n.children.toArray().length === drawn);
        if (!createdRoot) throw new Error('结果分组失败');
        createdRoot.userDescription = 'ASCII · ' + meta.filterName + ' · ' + meta.cols + '×' + meta.rows;
        // meta.glyphPlan 可有上千格（>60KB），不能塞进节点 tag 或 ack URL（GET 超长会静默失败）。
        const resultMeta = Object.assign({}, meta, { glyphSource: meta.glyphSource || 'bitmap', sourceKey: sourceKey, sourceId: String(src.nodeId) });
        delete resultMeta.glyphPlan;
        doc.executeCommand(DocumentCommand.createSetTagValueForKey(Selection.create(doc, createdRoot), ASCII_RESULT_KEY, JSON.stringify(resultMeta)));
        doc.executeCommand(DocumentCommand.createSetTagValueForKey(Selection.create(doc, src), ASCII_SOURCE_KEY, sourceKey));
        doc.executeCommand(DocumentCommand.createSetVisibility(Selection.create(doc, src), false));
        if (olds.length) doc.executeCommand(DocumentCommand.createDeleteSelection(Selection.create(doc, olds), true));
        doc.selection = createdRoot;
        success = true;
        return { ok: true, note: 'ascii ok', result: { shapes: drawn, ms: Date.now() - t0, meta: resultMeta, replaced: olds.map(n => String(n.nodeId)) } };
    } catch (e) {
        return { ok: false, note: String(e && e.message ? e.message : e) };
    } finally {
        try {
            if (!success) {
                const cleanup = spread.children.toArray().filter(n => !initialIds.has(String(n.nodeId)));
                if (cleanup.length) doc.executeCommand(DocumentCommand.createDeleteSelection(Selection.create(doc, cleanup), true));
                if (src.isVisible !== sourceWasVisible) doc.executeCommand(DocumentCommand.createSetVisibility(Selection.create(doc, src), sourceWasVisible));
                doc.selection = oldSel;
            }
        } catch (e) {}
    }
}

function dispatch(it) {
    const cmd = String(it.cmd || '');
    const args = it.args || {};
    if (cmd === 'noop') return { ok: true, note: 'noop ok', result: { ticks: ticks, echo: args } };
    if (cmd === 'ping') return { ok: true, note: 'pong', result: describeDoc() };
    if (cmd === 'fx') return doFx(args);
    if (cmd === 'select') return doSelect(args);
    if (cmd === 'layers') return doLayers();
    if (cmd === 'gateA') return doGateA(args);
    if (cmd === 'gateC') return doGateC(args);
    if (cmd === 'timing') return doTiming(args);
    if (cmd === 'reqfile') return doReqFile(args);
    if (cmd === 'ascii') return doAscii(args);
    return { ok: false, note: 'unknown cmd: ' + cmd };
}

function tick() {
    ticks += 1;
    try {
        const r = getJson(SERVER + '/v1/daemon/poll?after=' + lastId + '&script=' + encodeURIComponent(SCRIPT_ID), 5);
        if (!r || r.ok !== true) return;
        const items = r.items || [];
        for (let i = 0; i < items.length; i++) {
            const it = items[i];
            let out;
            try { out = dispatch(it); }
            catch (e) { out = { ok: false, note: String(e && e.message ? e.message : e) }; }
            try {
                getJson(SERVER + '/v1/daemon/ack?id=' + it.id +
                    '&ok=' + (out.ok ? 1 : 0) +
                    '&note=' + encodeURIComponent(out.note || '') +
                    '&result=' + encodeURIComponent(JSON.stringify(out.result || null)));
            } catch (e) {}
            if (it.id > lastId) lastId = it.id;
        }
        // 后端进程重启后命令 id 从头计数：认得实例标识就立刻把游标归零，
        // 否则新命令（id 更小）会被 after 过滤掉，脚本永远领不到——实测踩过。
        if (r.instance) {
            if (r.instance !== serverInstance) { serverInstance = r.instance; lastId = 0; }
        } else if (typeof r.last === 'number' && r.last < lastId) lastId = 0;
        if (typeof r.last === 'number' && r.last > lastId) lastId = r.last;
    } catch (e) { lastError = String(e && e.message ? e.message : e); }
}

function boot() {
    try {
        if (typeof globalThis !== 'undefined' && globalThis.__affinityDaemonTimer) {
            try { globalThis.__affinityDaemonTimer.cancel(); } catch (e) {}
        }
    } catch (e) {}
    SERVER = resolveServer();
    ensureWorkdir();
    try { console.log('DAEMON SERVER ' + SERVER + ' WORKDIR ' + WORKDIR); } catch (e) {}
    try {
        const st = getJson(SERVER + '/v1/daemon/state');
        const items = (st && st.items) || [];
        for (let i = 0; i < items.length; i++) if (items[i].id > lastId) lastId = items[i].id;
    } catch (e) {}
    timerHandle = setInterval(POLL_MS, tick);
    try { if (typeof globalThis !== 'undefined') globalThis.__affinityDaemonTimer = timerHandle; } catch (e) {}
    // 静默点火：自动化场景（MCP execute_script）下 app.alert 会弹模态框卡死脚本宿主，
    // 由 daemon-ignite.js 预先置 __AFF_DAEMON_QUIET = true 跳过提示。
    try {
        if (!(typeof globalThis !== 'undefined' && globalThis.__AFF_DAEMON_QUIET)) {
            app.alert('Affinity 常驻服务已点火（每 0.5 秒看一次管理器指令）。\n文档里选中一个像素图层后，管理器发 fx 指令即可出效果层。\n再跑一次本脚本 = 重启这个常驻。');
        }
    } catch (e) {}
}

try { boot(); } catch (err) {
    try {
        if (typeof globalThis !== 'undefined' && globalThis.__AFF_DAEMON_QUIET) {
            console.log('DAEMON BOOT FAIL: ' + String(err && err.message ? err.message : err));
        } else {
            app.alert(String(err && err.message ? err.message : err));
        }
    } catch (e) {}
}
