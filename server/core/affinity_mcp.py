"""Affinity MCP 通道（官方本地 MCP，127.0.0.1:6767）。

2026-12-19 发现的第三条线：Affinity 3.2+ 自带本地 MCP 服务器，**软件启动即监听**，
里面 execute_script 就是脚本引擎本体（libscriptingjs）。于是管理器不需要
UIA 替用户点「Affinity 常驻」，也不需要文件轮询守护脚本 —— 直接调脚本。

契约（实测，2026-12-19，Affinity 3.3.4.5118）：
  - 传输：MCP over SSE。GET /sse 先收一条 event:endpoint（含 ?sessionId=），
    之后所有 JSON-RPC 都 POST 到那个 endpoint，响应从 SSE 流里回来。
  - 工具：execute_script(script) → 返回脚本的 console.log 文本（脚本里的异常也回传）；
    render_spread(document_session_uuid, spread_index) → base64 JPEG；
    render_selection(document_session_uuid)；list/read/save 脚本库。
  - 脚本可用的 API：require('/application.js') 等，与脚本库里的脚本同源。

**文件系统沙箱（重要）**：MCP 触发的脚本只能读写 `app.userDesktopPath`（桌面根目录）
这一个位置；其它任何目录（含桌面子目录）一律 PERMISSION_DENIED。所以像素往返必须
落在桌面根目录的临时文件上，本模块统一用 `afx_in_<id>.raw` / `afx_out_<id>.png`，
用完即删。ScriptingPreferences.xml 的 <Folders> 是空的，且手工塞值无效。

**引擎**：需 libscriptingjs.dll 被加载。安装路径含非 ASCII 字符时它静默不加载，
execute_script 会一直回「The Affinity scripting engine has not been initialised.」——
本模块把这条错误翻译成可操作提示。
"""

import base64
import json
import os
import queue
import threading
import time
import urllib.error
import urllib.request

# 实测（Affinity 3.3.1，Windows）：MCP 只监听 IPv6 回环 ::1，127.0.0.1 直接拒连。
MCP_HOST = "::1"
MCP_PORT = 6767


def ui_ready(max_wait=25.0):
    """宿主窗口是否已经出来（能不能安全执行脚本的判据）。

    为什么需要：Affinity 启动 0.2 s 就开好 6767 监听，但此时 execute_script 会把宿主
    直接搞崩（实测 5 s 内进程消失、日志停在 "Installed"）。启动阶段只能等，
    等到它自己的主窗口真的可见了，脚本才是安全的。
    """
    try:
        import ctypes
        from ctypes import wintypes
    except Exception:  # noqa: BLE001
        return True
    u = ctypes.windll.user32
    CB = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    t0 = time.time()
    while True:
        hit = []

        def walk(h, _l):
            if not u.IsWindowVisible(h):
                return True
            b = ctypes.create_unicode_buffer(256)
            u.GetClassNameW(h, b, 256)
            if "Affinity.exe" in b.value:
                n = u.GetWindowTextLengthW(h)
                if n > 0:
                    hit.append(h)
                    return False
            return True

        u.EnumWindows(CB(walk), 0)
        if hit:
            return True
        if time.time() - t0 >= max_wait:
            return False
        time.sleep(0.4)


def _host_part(host):
    """IPv6 要塞进 URL 的方括号里，IPv4 不能加。"""
    return "[%s]" % host if ":" in host else host


# 本机回环绝不能走系统代理：公司机器上 HTTP_PROXY 会让 ::1 请求 407/超时。
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))

ENGINE_HINT = (
    "Affinity 脚本引擎未加载（libscriptingjs.dll）。最常见原因：安装路径含中文/非 ASCII 字符。"
    "请把 Affinity 装到纯英文路径（或从纯英文 junction 路径启动）后重启软件。"
)


class McpError(Exception):
    pass


class McpBridge:
    """一个 SSE 会话的 JSON-RPC 客户端。非线程安全，由调用方加锁复用。"""

    def __init__(self, host=MCP_HOST, port=MCP_PORT, timeout=600):
        self.base = "http://%s:%d" % (_host_part(host), port)
        self.timeout = timeout
        self._q = queue.Queue()
        self._event = None
        self._id = 0
        self._closed = False
        self.endpoint = None
        self._reader = threading.Thread(target=self._read_loop, daemon=True)
        self._reader.start()
        try:
            kind, payload = self._q.get(timeout=10)
        except queue.Empty:
            raise McpError("连不上 Affinity MCP（%s/sse 无响应）" % self.base)
        # 读线程连不上时会把异常字符串丢进队列；以前直接当 endpoint 用，
        # 结果 URL 里混进 "<urlopen error ...>" 这种带空格的串，报 InvalidURL 掩盖真因。
        if kind == "error":
            raise McpError("连不上 Affinity MCP（%s）：%s" % (self.base, payload))
        self.endpoint = payload
        self._rpc("initialize", {
            "protocolVersion": "2025-11-25",
            "capabilities": {},
            "clientInfo": {"name": "dsh-affinity-plugin", "version": "0.1"},
        })
        self._post({"jsonrpc": "2.0", "method": "notifications/initialized"})
        # 引擎没起来时 execute_script 必然失败，这里先读 preamble 把门禁满足
        try:
            self.call_tool("read_sdk_documentation_topic", {"filename": "preamble"}, quiet=True)
        except McpError:
            pass

    # ---- 传输 -------------------------------------------------------------
    def _read_loop(self):
        try:
            req = urllib.request.Request(self.base + "/sse", headers={"Accept": "text/event-stream"})
            resp = _OPENER.open(req, timeout=self.timeout)
            for raw in resp:
                if self._closed:
                    return
                line = raw.decode("utf-8", "replace").strip()
                if line.startswith("event:"):
                    self._event = line.split(":", 1)[1].strip()
                elif line.startswith("data:"):
                    kind = "endpoint" if self._event == "endpoint" else "message"
                    self._q.put((kind, line.split(":", 1)[1].strip()))
        except Exception as e:  # 流断了：把异常交回主线程
            self._q.put(("error", str(e)))

    def _post(self, obj):
        data = json.dumps(obj).encode()
        req = urllib.request.Request(self.base + self.endpoint, data=data,
                                     headers={"Content-Type": "application/json"})
        _OPENER.open(req, timeout=60).read()

    def _rpc(self, method, params=None):
        self._id += 1
        mid = self._id
        msg = {"jsonrpc": "2.0", "id": mid, "method": method}
        if params is not None:
            msg["params"] = params
        self._post(msg)
        while True:
            try:
                kind, payload = self._q.get(timeout=self.timeout)
            except queue.Empty:
                raise McpError("Affinity MCP 超时（%.0fs）：%s" % (self.timeout, method))
            if kind == "error":
                raise McpError("Affinity MCP 连接断开：%s" % payload)
            if kind != "message":
                continue
            try:
                m = json.loads(payload)
            except ValueError:
                continue
            # Affinity 的 SSE 偶尔会先吐一个裸数字（进度/心跳），不能当 dict 用
            if not isinstance(m, dict):
                continue
            if m.get("id") == mid:
                if "error" in m:
                    raise McpError(str(m["error"]))
                return m.get("result", {})

    def close(self):
        self._closed = True

    # ---- 工具层 -----------------------------------------------------------
    def call_tool(self, name, args=None, quiet=False):
        """返回 (is_error, text, images[list[bytes]])。"""
        res = self._rpc("tools/call", {"name": name, "arguments": args or {}})
        is_err = bool(res.get("isError"))
        texts, images = [], []
        for c in res.get("content", []):
            if c.get("type") == "text":
                texts.append(c.get("text", ""))
            elif c.get("type") == "image":
                try:
                    images.append(base64.b64decode(c.get("data", "")))
                except Exception:
                    pass
        text = "".join(texts)
        if is_err and not quiet and "scripting engine has not been initialised" in text:
            raise McpError(ENGINE_HINT)
        return is_err, text, images

    def execute(self, script):
        """跑一段 JS，返回它 console.log 出来的文本（错误也照原文返回）。"""
        is_err, text, _ = self.call_tool("execute_script", {"script": script})
        if is_err:
            if "scripting engine has not been initialised" in text:
                raise McpError(ENGINE_HINT)
            raise McpError("脚本执行失败：" + text.strip()[:400])
        return text

    def render_spread(self, document_uuid, spread_index=0):
        is_err, text, images = self.call_tool(
            "render_spread", {"document_session_uuid": document_uuid, "spread_index": spread_index})
        if is_err or not images:
            raise McpError("渲染失败：" + (text or "无图像返回"))
        return images[0]

    def render_selection(self, document_uuid):
        is_err, text, images = self.call_tool(
            "render_selection", {"document_session_uuid": document_uuid})
        if is_err or not images:
            raise McpError("渲染选区失败：" + (text or "无图像返回"))
        return images[0]


# ---- 高层：状态 / 应用效果 ------------------------------------------------

JS_STATUS = r"""
const {Document}=require('/document.js');
const {app}=require('/application.js');
function tagOf(n){ try{ return String(n[Symbol.toStringTag]||''); }catch(e){ return ''; } }
function main(){
  const out={version:app.version, desktop:app.userDesktopPath, documents:[], current:null};
  for(const d of Document.all){
    const o={uuid:d.sessionUuid, title:d.title||'', dpi:0, layers:0, pages:0,
             w:0, h:0, selection:null, selectedCount:0, selTag:'', selKind:'', selDesc:'',
             selRaster:false, undo:'', hist:0};
    try{ o.dpi=d.dpi; }catch(e){}
    try{ o.w=d.widthPixels; o.h=d.heightPixels; }catch(e){}
    try{ o.layers=d.layers.length; }catch(e){}
    try{ o.pages=d.pageCount; }catch(e){}
    try{ o.hist=d.history? d.history.position : 0; }catch(e){}
    /* hist==0 时读 undoDescription 会抛 INVALID_OP（实测）；只有真的操作过才有上一步 */
    if(o.hist>0){ try{ o.undo=String(d.undoDescription||''); }catch(e){} }
    try{
      const sel=d.selection;
      o.selectedCount = sel? sel.length : 0;
      const n=sel? sel.firstNode : null;
      if(n){
        o.selTag = tagOf(n);
        o.selKind = (function(t){
          if(/FilterRasterNode$/.test(t)) return 'filter';
          if(/RasterNode$/.test(t)) return 'raster';
          if(/CurveNode$/.test(t)) return 'curve';
          if(/TextNode$/.test(t)) return 'text';
          if(/ImageNode$/.test(t)) return 'image';
          if(/GroupNode$/.test(t)||/LogicalNode$/.test(t)) return 'group';
          return t? 'node' : '';
        })(o.selTag);
        try{ o.selDesc=String(n.description||''); }catch(e){}
        if(n.rasterInterface){
          o.selection={w:n.rasterInterface.width, h:n.rasterInterface.height};
          o.selRaster=true;
        }
      }
    }catch(e){}
    out.documents.push(o);
  }
  try{ out.current = Document.current? Document.current.sessionUuid : null; }catch(e){}
  console.log(JSON.stringify(out));
}
main();
"""

JS_READ_PIXELS = r"""
const {Document}=require('/document.js');
const {app}=require('/application.js');
const {File}=require('/fs.js');
function main(){
  const doc=Document.current;
  if(!doc){ console.log(JSON.stringify({error:'NO_DOCUMENT'})); return; }
  const sel=doc.selection;
  const node=sel? sel.firstNode : null;
  if(!node||!node.rasterInterface){ console.log(JSON.stringify({error:'NO_RASTER_SELECTION'})); return; }
  const ri=node.rasterInterface, w=ri.width, h=ri.height;
  /* 必须传 true：createCompatibleBuffer() 不带参只分配、不复制像素（实测全是垃圾） */
  const buf=ri.createCompatibleBuffer(true);
  const u8=new Uint8Array(buf.buffer||buf);
  const px=w*h;
  let fmt='rgba';
  if(u8.length===px*3) fmt='rgb'; else if(u8.length===px) fmt='gray';
  const path=app.userDesktopPath+'\\__AFX_IN__';
  const f=File.create(path,'wb');
  try{ f.write(u8,u8.length); } finally { f.close(); }
  let nodeId=null;
  try{ nodeId=String(node.nodeId); }catch(e){}
  console.log(JSON.stringify({ok:true, path:path, w:w, h:h, fmt:fmt, bytes:u8.length,
                              docUuid:doc.sessionUuid, docName:doc.title||'',
                              nodeId:nodeId}));
}
main();
"""

JS_ADD_LAYER = r"""
const {Document}=require('/document.js');
const {Bitmap, RasterFormat}=require('/rasterobject.js');
const {RasterNodeDefinition, NodeChildType}=require('/nodes.js');
const {AddChildNodesCommandBuilder}=require('/commands.js');
function main(){
  const png=__PNG__;
  const desc=__DESC__;
  const doc=Document.current;
  if(!doc){ console.log(JSON.stringify({error:'NO_DOCUMENT'})); return; }
  const bmp=Bitmap.loadFromFile(png, RasterFormat.RGBA8);
  if(!bmp){ console.log(JSON.stringify({error:'BITMAP_LOAD_FAILED', png:png})); return; }
  const def=RasterNodeDefinition.create(RasterFormat.RGBA8);
  def.bitmap=bmp;
  const b=AddChildNodesCommandBuilder.create();
  b.addRasterNode(def);
  /* 必须显式 setInsertionTarget(spread)：不设时命令「执行成功」但节点不落盘（实测踩过） */
  b.setInsertionTarget(doc.currentSpread);
  const cmd=b.createCommand(true, NodeChildType.Main);
  doc.executeCommand(cmd, false);
  if(desc){ try{ doc.setLayerDescription(desc); }catch(e){} }
  /* 新层就是最顶层：把 nodeId 带回去，「重调」靠它原地换像素 */
  let nodeId=null;
  try{ nodeId=String(doc.layers.at(doc.layers.length-1).nodeId); }catch(e){}
  /* 新层落好就选中它：紧接着再点一个滤镜时，读到的就是这一层（叠加链的入口） */
  try{ doc.selection=[doc.layers.at(doc.layers.length-1)]; }catch(e){}
  console.log(JSON.stringify({ok:true, layers:doc.layers.length, docUuid:doc.sessionUuid,
                              nodeId:nodeId, docTitle:doc.title||''}));
}
main();
"""

# 原地换像素：createReplaceBitmap 是唯一能改「已存在图层」内容的命令。
# 实测：图层数不变、nodeId 不变、像素变成新图 —— 这才是「可反复调」的底子。
JS_REPLACE_BITMAP = r"""
const {Document}=require('/document.js');
const {DocumentCommand}=require('/commands.js');
const {Selection}=require('/selections.js');
const {Bitmap, RasterFormat}=require('/rasterobject.js');
function findDoc(uuid){
  for(const d of Document.all){ if(!uuid || d.sessionUuid===uuid) return d; }
  return null;
}
function findNode(doc, id){
  const stack=[];
  const layers=doc.layers;
  for(let i=0;i<layers.length;i++) stack.push(layers.at(i));
  while(stack.length){
    const n=stack.pop();
    if(!n) continue;
    try{ if(String(n.nodeId)===String(id)) return n; }catch(e){}
    try{ if(n.children){ for(const c of n.children) stack.push(c); } }catch(e){}
  }
  return null;
}
function main(){
  const png=__PNG__, desc=__DESC__, docUuid=__DOC__, nodeId=__NODE__;
  const doc=findDoc(docUuid);
  if(!doc){ console.log(JSON.stringify({error:'NO_DOCUMENT'})); return; }
  const node=findNode(doc, nodeId);
  if(!node){ console.log(JSON.stringify({error:'NODE_GONE'})); return; }
  if(!node.rasterInterface){ console.log(JSON.stringify({error:'NOT_RASTER'})); return; }
  const bmp=Bitmap.loadFromFile(png, RasterFormat.RGBA8);
  if(!bmp){ console.log(JSON.stringify({error:'BITMAP_LOAD_FAILED', png:png})); return; }
  const sel=Selection.create(doc, node);
  const cmd=DocumentCommand.createReplaceBitmap(sel, bmp);
  doc.executeCommand(cmd, false);
  if(desc){ try{ doc.setLayerDescription(desc, sel); }catch(e){} }
  console.log(JSON.stringify({ok:true, nodeId:String(node.nodeId), layers:doc.layers.length,
                              docUuid:doc.sessionUuid}));
}
main();
"""

JS_DELETE_FILES = r"""
const {promises: fsp}=require('/fs.js');
const paths=__PATHS__;
const gone=[];
for(const p of paths){
  try{
    const pr=fsp.remove(p);
    if(pr && pr.catch) pr.catch(()=>{});
    gone.push(p);
  }catch(e){ /* 不存在或已删 */ }
}
console.log(JSON.stringify({deleted:gone}));
"""

# ---- 原生（A 类）活滤镜：落层 / 改参 / 探测 / 删除 -------------------------------
# 原生活滤镜是 Affinity 自己的滤镜节点（不是像素层）：脚本建出来的那一层在软件里
# 可以继续用原生参数面板调，所以这里只负责「建节点·改参数·读回来」，不改像素。
JS_NATIVE_COMMON = r"""
function tagOf(n){ try{ return String(n[Symbol.toStringTag]||''); }catch(e){ return ''; } }
function readParams(p){
  const o={};
  if(!p) return o;
  let proto=[];
  try{ proto=Object.getOwnPropertyNames(Object.getPrototypeOf(p)); }catch(e){ return o; }
  for(const k of proto){
    if(k==='constructor'||k.indexOf('is')===0) continue;
    let v; try{ v=p[k]; }catch(e){ continue; }
    if(typeof v==='function') continue;
    if(v && typeof v==='object'){ if(typeof v.value==='number') o[k]=v.value; }
    else if(typeof v==='number'||typeof v==='boolean') o[k]=v;
  }
  return o;
}
function setParams(p, obj){
  for(const k in obj){
    const v=obj[k];
    if(v===null||v===undefined) continue;
    let cur; try{ cur=p[k]; }catch(e){ continue; }
    if(typeof cur==='number'){ p[k]=Number(v); }
    else if(typeof cur==='boolean'){ p[k]=!!v; }
    else if(cur && typeof cur==='object' && typeof cur.value==='number'){ p[k]=Number(v); }
  }
}
"""

JS_NATIVE_APPLY = JS_NATIVE_COMMON + r"""
function main(){
  const {Document}=require('/document.js');
  const N=require('/nodes.js');
  const {AddChildNodesCommandBuilder}=require('/commands.js');
  const key=__KEY__;
  const vals=__VALS__;
  const doc=Document.current;
  if(!doc){ console.log(JSON.stringify({error:'NO_DOCUMENT'})); return; }
  const P=N[key+'FilterParameters'], D=N[key+'FilterRasterNodeDefinition'];
  if(!P||!D){ console.log(JSON.stringify({error:'UNKNOWN_FILTER', key:key})); return; }
  const sel=doc.selection, src=sel? sel.firstNode : null;
  if(!src||!src.rasterInterface){ console.log(JSON.stringify({error:'NO_RASTER_SELECTION'})); return; }
  const p=P.create();
  setParams(p, vals);
  const sent=readParams(p);
  const b=AddChildNodesCommandBuilder.create();
  b.addNode(D.create(p));
  doc.selection=[src];
  const h0=doc.history.position;
  doc.executeCommand(b.createCommand(true), false);
  const node=doc.selection.firstNode;
  console.log(JSON.stringify({ok:true, tag:tagOf(node), desc:String(node.description||''),
    params:readParams(node&&node.parameters), sent:sent, hist0:h0, hist:doc.history.position,
    undo:String(doc.undoDescription||''), layers:doc.layers.length, docUuid:doc.sessionUuid}));
}
main();
"""

JS_NATIVE_SET = JS_NATIVE_COMMON + r"""
function main(){
  const {Document}=require('/document.js');
  const N=require('/nodes.js');
  const {DocumentCommand}=require('/commands.js');
  const key=__KEY__;
  const vals=__VALS__;
  const doc=Document.current;
  if(!doc){ console.log(JSON.stringify({error:'NO_DOCUMENT'})); return; }
  const node=doc.selection? doc.selection.firstNode : null;
  if(!node){ console.log(JSON.stringify({error:'NO_SELECTION'})); return; }
  const t=tagOf(node);
  if(t!==key+'FilterRasterNode'){ console.log(JSON.stringify({error:'NOT_TARGET', tag:t, want:key})); return; }
  const P=N[key+'FilterParameters'];
  const p=P.create();
  /* 关键：createSetXxx 是整份替换，没给的参数会掉回默认值 —— 必须先拷现状再覆盖 */
  setParams(p, readParams(node.parameters));
  setParams(p, vals);
  const fn=DocumentCommand['createSet'+key+'FilterParameters'];
  if(typeof fn!=='function'){ console.log(JSON.stringify({error:'NO_SET_COMMAND', key:key})); return; }
  doc.executeCommand(fn(doc.selection, p), false);
  console.log(JSON.stringify({ok:true, tag:t, params:readParams(node.parameters),
    hist:doc.history.position, undo:String(doc.undoDescription||'')}));
}
main();
"""

JS_NATIVE_DETECT = JS_NATIVE_COMMON + r"""
function main(){
  const {Document}=require('/document.js');
  const doc=Document.current;
  if(!doc){ console.log(JSON.stringify({error:'NO_DOCUMENT'})); return; }
  const node=doc.selection? doc.selection.firstNode : null;
  const t=node? tagOf(node) : '';
  const m=/^(\w+)FilterRasterNode$/.exec(t);
  const out={ok:true, title:String(doc.title||''), docUuid:doc.sessionUuid,
    w:doc.widthPixels, h:doc.heightPixels, dpi:doc.dpi, layers:doc.layers.length,
    selTag:t, selDesc:String((node&&node.description)||''), filterKey:m? m[1] : null,
    params:(m&&node.parameters)? readParams(node.parameters) : null,
    hist:doc.history.position};
  console.log(JSON.stringify(out));
}
main();
"""

JS_NATIVE_REMOVE = JS_NATIVE_COMMON + r"""
function main(){
  const {Document}=require('/document.js');
  const {DocumentCommand}=require('/commands.js');
  const doc=Document.current;
  if(!doc){ console.log(JSON.stringify({error:'NO_DOCUMENT'})); return; }
  const node=doc.selection? doc.selection.firstNode : null;
  if(!node){ console.log(JSON.stringify({error:'NO_SELECTION'})); return; }
  const t=tagOf(node);
  if(!/FilterRasterNode$/.test(t)){ console.log(JSON.stringify({error:'NOT_TARGET', tag:t})); return; }
  doc.executeCommand(DocumentCommand.createDeleteSelection(doc.selection, false), false);
  console.log(JSON.stringify({ok:true, hist:doc.history.position, layers:doc.layers.length,
    undo:String(doc.undoDescription||'')}));
}
main();
"""

JS_NATIVE_UNDO = r"""
const {Document}=require('/document.js');
const doc=Document.current;
if(!doc){ console.log(JSON.stringify({error:'NO_DOCUMENT'})); }
else { doc.undo(); console.log(JSON.stringify({ok:true, hist:doc.history.position, undo:String(doc.undoDescription||'')})); }
"""


def js_string(value):
    """把 Python 字符串安全地嵌成 JS 字符串字面量。"""
    return json.dumps(value, ensure_ascii=False)


class AffinitySession:
    """一次连接的生命周期封装：status / 读取像素 / 落效果层。"""

    def __init__(self, host=MCP_HOST, port=MCP_PORT):
        self._lock = threading.Lock()
        self._bridge = McpBridge(host, port)

    def close(self):
        self._bridge.close()

    # 每段脚本都必须先读 preamble？不需要：一个会话读一次即可（initialize 里已读）。
    def _run(self, script):
        with self._lock:
            return self._bridge.execute(script)

    @staticmethod
    def _json_of(text):
        for line in reversed([l.strip() for l in str(text or "").splitlines() if l.strip()]):
            if line.startswith("{") and line.endswith("}"):
                try:
                    return json.loads(line)
                except ValueError:
                    continue
        raise McpError("脚本没有返回 JSON：" + str(text)[:200])

    def status(self):
        data = self._json_of(self._run(JS_STATUS))
        data["mcp"] = "up"
        return data

    def read_selected_pixels(self):
        """让 Affinity 把当前选中图层的像素写成桌面上的临时 .raw，返回元信息。"""
        stamp = "%d_%d" % (int(time.time() * 1000), os.getpid())
        script = JS_READ_PIXELS.replace("__AFX_IN__", "afxp_in_%s.raw" % stamp)
        info = self._json_of(self._run(script))
        if info.get("error"):
            raise McpError(_read_error_text(info["error"]))
        return info

    def add_png_layer(self, png_path, description):
        script = (JS_ADD_LAYER
                  .replace("__PNG__", js_string(png_path))
                  .replace("__DESC__", js_string(description)))
        info = self._json_of(self._run(script))
        if info.get("error"):
            raise McpError(_add_error_text(info["error"], png_path))
        return info

    def replace_png(self, doc_uuid, node_id, png_path, description=None):
        """把已存在图层的像素换成 png_path（图层身份/顺序不变，历史里只多一条）。"""
        script = (JS_REPLACE_BITMAP
                  .replace("__PNG__", js_string(png_path))
                  .replace("__DESC__", js_string(description or ""))
                  .replace("__DOC__", js_string(doc_uuid or ""))
                  .replace("__NODE__", str(int(node_id))))
        info = self._json_of(self._run(script))
        if info.get("error"):
            raise McpError(_replace_error_text(info["error"]))
        return info

    def delete_files(self, paths):
        real = [p for p in paths if p]
        if not real:
            return []
        try:
            info = self._json_of(self._run(JS_DELETE_FILES.replace("__PATHS__", json.dumps(real))))
            return info.get("deleted", [])
        except Exception:
            return []

    # ---- 原生（A 类）滤镜 -------------------------------------------------
    def native_apply(self, key, params):
        """在选中像素层上挂一个原生滤镜节点（参数走 FilterParameters.create()）。"""
        script = (JS_NATIVE_APPLY
                  .replace("__KEY__", js_string(key))
                  .replace("__VALS__", json.dumps(params or {})))
        info = self._json_of(self._run(script))
        if info.get("error"):
            raise McpError(_native_error_text(info))
        return info

    def native_set(self, key, params):
        """改「当前选中的那个原生滤镜层」的参数（DocumentCommand.createSetXxx)。"""
        script = (JS_NATIVE_SET
                  .replace("__KEY__", js_string(key))
                  .replace("__VALS__", json.dumps(params or {})))
        info = self._json_of(self._run(script))
        if info.get("error"):
            raise McpError(_native_error_text(info))
        return info

    def native_detect(self):
        info = self._json_of(self._run(JS_NATIVE_DETECT))
        if info.get("error"):
            raise McpError(_native_error_text(info))
        return info

    def native_remove(self):
        info = self._json_of(self._run(JS_NATIVE_REMOVE))
        if info.get("error"):
            raise McpError(_native_error_text(info))
        return info

    def native_undo(self):
        info = self._json_of(self._run(JS_NATIVE_UNDO))
        if info.get("error"):
            raise McpError(_native_error_text(info))
        return info


def _read_error_text(code):
    if code == "NO_DOCUMENT":
        return "Affinity 里没有打开的文档"
    if code == "NO_RASTER_SELECTION":
        return "请先在 Affinity 里选中一个像素图层（Image / Pixel）"
    return code


def _add_error_text(code, png):
    if code == "NO_DOCUMENT":
        return "Affinity 里没有打开的文档"
    if code == "BITMAP_LOAD_FAILED":
        return "读不回结果图（沙箱只放行桌面根目录）：%s" % png
    return code


def _replace_error_text(code):
    if code == "NO_DOCUMENT":
        return "Affinity 里找不到那个文档（关了？）"
    if code == "NODE_GONE":
        return "效果层已经不在了（被删/被合并/文档重开），只能重新应用"
    if code == "NOT_RASTER":
        return "目标图层不是像素层，没法换像素"
    if code == "BITMAP_LOAD_FAILED":
        return "读不回结果图（沙箱只放行桌面根目录）"
    return code


def _native_error_text(info):
    code = info.get("error")
    if code == "NO_DOCUMENT":
        return "Affinity 里没有打开的文档"
    if code == "NO_RASTER_SELECTION":
        return "请先在 Affinity 里选中一个像素图层（图片 / 像素层）"
    if code == "NO_SELECTION":
        return "Affinity 里没有选中任何图层"
    if code == "NOT_TARGET":
        tag = info.get("tag") or "?"
        want = info.get("want") or ""
        if want:
            return "当前选中的不是 %s 的滤镜层（现在选的是 %s）——请在 Affinity 里选中那一层" % (want, tag)
        return "当前选中的图层不是原生滤镜层（现在选的是 %s）" % tag
    if code == "UNKNOWN_FILTER":
        return "没有这个原生滤镜：%s" % info.get("key")
    if code == "NO_SET_COMMAND":
        return "这个滤镜没有改参数的命令：%s" % info.get("key")
    return str(code)

def probe(host=MCP_HOST, port=MCP_PORT, timeout=5):
    """轻量探测：端口是否在监听 + 能否 initialize（不建长会话）。"""
    import socket
    try:
        s = socket.create_connection((host, port), timeout=timeout)
    except OSError:
        # ::1 不通时再试 IPv4（免得换版本以后探测假阴性）
        try:
            s = socket.create_connection(("127.0.0.1", port), timeout=timeout)
        except OSError:
            return {"listening": False}
    s.close()
    return {"listening": True}


def build_description(recipe):
    """userDescription 里存配方：可读前缀 + 机器可解析的 affinityFx: JSON。"""
    tag = "affinityFx:"
    plugin = recipe.get("plugin", "")
    params = recipe.get("params", {}) or {}
    if plugin == "fx.filters":
        pid = str(params.get("preset") or recipe.get("preset") or "")
        nm = params.get("filter") or ""
        if not nm and pid:
            # 预设落到图层描述时显示中文名，而不是 id（id 已存在 params JSON 里，可回解析）
            try:
                from core import presets as _presets
                nm = ((_presets.get(pid) or {}).get("name") or pid)
            except Exception:  # noqa: BLE001
                nm = pid
        nm = nm or "?"
        if "intensity" in params:
            head = "fx·%s·%s%%" % (nm, params.get("intensity"))
        else:
            head = "fx·%s" % nm
    elif plugin == "fx.halftone":
        head = "halftone·%s" % params.get("kind", "dot")
    elif plugin == "cutout.auto":
        head = "cutout·%s" % params.get("model", "auto")
    else:
        head = plugin
    payload = {"v": 1, "plugin": plugin, "name": recipe.get("name", ""),
               "params": params, "src": recipe.get("src", ""),
               "w": recipe.get("w", 0), "h": recipe.get("h", 0),
               "fmt": recipe.get("fmt", "rgba"), "ts": int(time.time() * 1000)}
    return head + " | " + tag + json.dumps(payload, ensure_ascii=False)
