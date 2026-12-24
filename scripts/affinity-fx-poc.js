/*
affinity-fx-poc.js — Affinity ⇄ 效果后端 最小对接 PoC（M2）

放哪里：Affinity 的 Scripts 目录（Edit ▸ Preferences ▸ Scripts 可看到路径），
然后用脚本菜单运行；或按官方示例用 require('/examples/xxx.js').main()。

做什么：
  1) 取当前选中的一个图层（RasterNode / ImageNode）；
  2) 把它的像素读出来，写成 raw RGBA 文件（插件无法 POST 请求体，见 docs/M2-acceptance.md）；
  3) 用 GET 把「文件路径 + 参数」发给本机 127.0.0.1:8799 的效果后端；
  4) 后端处理完写 PNG，脚本读回 PNG 作为新图层插入文档。

状态：**未在 Affinity 里跑过**（本机写 PoC 时 Affinity 未启动）。API 调用全部对着
官方 JSLib（research/JSLib.zip，2026 版）写成，逐条依据见文末注释；仍可能有运行时差异，
请按 docs/M2-acceptance.md 的清单逐项核对，任何一步报错把整段 console 输出发回来。

已知取舍（PoC 阶段，不是最终形态）：
  - 同步 do() 会阻塞界面：40s 级的大图滤镜期间 Affinity 会假死，属预期；
  - 工作目录写死，路径若被文件沙箱拒绝就改下面的 WORKDIR；
  - 只做「选中一个图层 → 出一个新图层」，不改原图层、不做选区、不做预览。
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

// ---- 可改配置 -------------------------------------------------------------
const SERVER = 'http://127.0.0.1:8799';
// 若 Affinity 的文件沙箱拒绝这个目录，改成桌面下任意文件夹（社区证据：写入常被限在 Desktop）
const WORKDIR = 'D:\\02-Projects\\dshplace\\affinity-plugin\\_work';
const TIMEOUT_SEC = 900;

// PoC 先给 6 个，后端 GET /v1/fx 有全量 27 个
const FILTERS = ['photocopy', 'neon', 'watercolor', 'flat', 'risograph', 'chrome'];

// ---- 小工具 ---------------------------------------------------------------
function ping() {
    try {
        const req = HttpRequest.create(SERVER + '/v1/ping', RequestMethod.Get);
        req.setTimeoutInSec(5);
        const res = req.do();
        if (!res || !res.response) return null;
        return JSON.parse(res.response.content);
    } catch (e) {
        return null;
    }
}

function isOk(result) {
    return (result && result.value !== undefined ? result.value : result) === DialogResult.Ok.value;
}

function getJson(url) {
    const req = HttpRequest.create(url, RequestMethod.Get);
    req.setTimeoutInSec(TIMEOUT_SEC);
    const res = req.do();
    const content = res && res.response ? res.response.content : '';
    let payload = null;
    try {
        payload = JSON.parse(content);
    } catch (e) {
        throw new Error('server returned non-JSON: ' + String(content).slice(0, 300));
    }
    if (!payload.ok) {
        throw new Error('server error: ' + (payload.error || content));
    }
    return payload;
}

function writeRaw(path, u8) {
    // 目录不存在时先试着建；建不了就让下面的 File.create 抛更具体的错
    try {
        FileSystemApi.createDirectories(WORKDIR);
    } catch (e) {
        // ignore: 目录已存在或不允许创建
    }
    const f = File.create(path, 'wb');
    try {
        f.write(u8, u8.length);
    } finally {
        f.close();
    }
}

// 像素通道数由数据量反推：w*h*3=RGB8，w*h*4=RGBA8
function rawFmt(width, height, bytes) {
    const px = width * height;
    if (bytes === px * 4) return 'rgba';
    if (bytes === px * 3) return 'rgb';
    if (bytes === px) return 'gray';
    throw new Error('unexpected pixel buffer: ' + bytes + ' bytes for ' + width + 'x' + height);
}

// 选中图层 → 一张 RGBA8 Bitmap（copyContents=true 取当前渲染结果）
function readSelectedPixels(node) {
    if (!node) throw new Error('nothing selected');
    const ri = node.rasterInterface;
    if (!ri) throw new Error('selected layer has no raster interface (select a pixel/Image layer)');
    const width = ri.width;
    const height = ri.height;
    const buffer = ri.createCompatibleBuffer(true);   // PixelBuffer
    const u8 = new Uint8Array(buffer.buffer);
    return { width: width, height: height, u8: u8, fmt: rawFmt(width, height, u8.length) };
}

// PNG → 新图层（follows JSLib/examples/bitmapWriter.js）
function addPngAsLayer(doc, pngPath) {
    const bmp = Bitmap.loadFromFile(pngPath, RasterFormat.RGBA8);
    if (!bmp) throw new Error('Bitmap.loadFromFile returned null: ' + pngPath);
    const def = ImageNodeDefinition.create(RasterFormat.RGBA8);
    def.userDescription = 'affinity-fx';
    def.bitmap = bmp;
    doc.addNode(def, null, undefined, false);
}

// ---- 主流程 ---------------------------------------------------------------
function buildDialog(info) {
    const dlg = Dialog.create('Affinity FX (PoC)');
    const col = dlg.addColumn();

    const srv = col.addGroup('后端');
    srv.addStaticText('server', info ? JSON.stringify(info.service) + ' v' + info.version : '未连接');
    srv.addStaticText('queue', info ? JSON.stringify(info.queue) : '-');

    const g = col.addGroup('滤镜');
    dlg.filter = g.addComboBox('Filter', FILTERS, FILTERS[0]);
    dlg.strength = g.addUnitValueEditor('Intensity %', UnitType.Number, UnitType.Number, 60, 0, 100)
        .setShowPopupSlider(true)
        .setPrecision(0);

    const c = col.addGroup('抠图（当前图层整图）');
    dlg.doClipping = c.addSwitch('同时跑一次自动抠图', false);

    return dlg;
}

function main() {
    const doc = Document.current;
    if (!doc) {
        app.alert('请先打开一个文档');
        return;
    }

    const info = ping();
    if (!info) {
        app.alert('连不上效果后端 ' + SERVER + '\n先在 DSH 里跑：\n' +
                  'python affinity-plugin/server/effect_server.py --port 8799');
        return;
    }

    const dlg = buildDialog(info);
    const res = dlg.runModal();
    if (!isOk(res)) {
        return;
    }

    const node = doc.selection ? doc.selection.firstNode : null;
    if (!node) {
        app.alert('请先选中一个像素图层（Image / Pixel layer）');
        return;
    }

    const px = readSelectedPixels(node);
    const stamp = String(Date.now());
    const inPath = WORKDIR + '\\in_' + stamp + '.raw';
    const outPath = WORKDIR + '\\out_' + stamp + '.png';

    writeRaw(inPath, px.u8);

    const base = [
        'in=' + encodeURIComponent(inPath),
        'w=' + px.width,
        'h=' + px.height,
        'fmt=' + px.fmt,
    ];

    const filter = dlg.filter.value;
    const spec = JSON.stringify({ intensity: Number(dlg.strength.value) / 100 });
    let url = SERVER + '/v1/file/fx/style?' + base.join('&') +
              '&out=' + encodeURIComponent(outPath) +
              '&name=' + encodeURIComponent(filter) +
              '&spec=' + encodeURIComponent(spec) +
              '&ppm=11.811&scale=down';
    let out = getJson(url);

    if (dlg.doClipping.value) {
        const cutPath = WORKDIR + '\\cut_' + stamp + '.png';
        out = getJson(SERVER + '/v1/file/auto?' + base.join('&') +
                      '&out=' + encodeURIComponent(cutPath) +
                      '&model=auto&alpha=decontaminate');
        addPngAsLayer(doc, cutPath);
    }

    addPngAsLayer(doc, out.out);
    console.log('affinity-fx done: ' + JSON.stringify(out));
}

module.exports.main = main;

/*
依据（官方 JSLib）：
  - HttpRequest.create(url, RequestMethod.Get) / setTimeoutInSec / do() → result.response.content
      network.js:HttpRequest；tests/networkTests.js:HttpRequestGetTest
  - 没有设置请求体的 API：network.js 全文只有 setHeaderValue/getHeaderValue/do/doAsync
  - node.rasterInterface.width/height、createCompatibleBuffer(copyContents) → PixelBuffer
      nodes.js:2166-2194（RasterNode）
  - PixelBuffer.buffer 是 ArrayBuffer：rasterobject.js:PixelBuffer.get buffer
  - File.create(path,'wb') / write(buffer,length) / close()：fs.js:File
  - Bitmap.loadFromFile(path, RasterFormat.RGBA8)：rasterobject.js:Bitmap
  - ImageNodeDefinition.create(format); def.bitmap = bmp; doc.addNode(def,null,undefined,false)
      examples/bitmapWriter.js
  - doc.selection.firstNode：selections.js:Selection
*/
