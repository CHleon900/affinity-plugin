# Affinity 插件

给 Affinity V3 用的插件系统 + 本地效果后端（**127.0.0.1 HTTP：抠图 + 一格滤镜**）。

## 开源边界

本仓（管理器 + 宿主脚本 + 后端框架）以 MIT 发布，见 `LICENSE`。

**不含的第三方东西**：Adobe Photoshop SDK 示例代码（许可禁止再分发）、由它编译的 PS 桥接插件、滤镜效果参考图集，都不在本仓；用户也用不到——PS 桥接目前没进安装包。抠图功能依赖外部的抠图工具链与模型，默认不打包，路径用 `AFFINITY_FX_TOOLS_DIR` / `CUTOUT_MODELS_HOME` 指定，不配则相关接口返回"未配置"，其余功能照常。

**滤镜算法不在本仓**：PS 风格滤镜库以闭源插件包 `fx.gallery.affpkg` 的形式随安装包分发，
源码在同级私有目录 `../affinity-plugin-closed`。开源仓里没有 `gallery_core.py` / `fx_params.py`，
没装这个包时滤镜库为空，其余功能（抠图、预设、插件管理）照常可用。

安装包内附 `THIRD_PARTY_LICENSES.txt`（Python / NumPy / SciPy / Pillow 等组件的许可全文）与
`LICENSE-fx.gallery.txt`（闭源滤镜包的使用条款）；两者由 `packaging/build_package.ps1` 自动放进安装目录。

## 插件包（.affpkg）

```
your-plugin.affpkg (zip)
├─ manifest.json        # schema/id/name/version/entry/api，provides.pixel_filters
└─ lib/…                # entry 指向的模块，可带兄弟模块/模型文件
```

manifest 最小形：

```json
{
  "schema": "affinity-plugin/1",
  "id": "fx.example",
  "name": "示例滤镜",
  "version": "1.0.0",
  "entry": "lib/entry.py",
  "api": 1,
  "provides": { "pixel_filters": "*" }
}
```

`provides.pixel_filters` 写 `"*"` 时由 entry 模块的 `FILTERS` 自报清单；
也可以写成 `[{"key": "...", "name": "...", "group": "...", "params": [...]}]`。

entry 模块契约：

```python
FILTERS = {"myFilter": lambda image, params: image}   # image=PIL.Image, params=dict
META = {"myFilter": {"name": "我的滤镜", "group": "艺术",
                     "params": [{"key": "strength", "label": "强度", "min": 0, "max": 1,
                                 "step": 0.01, "default": 1}],
                     "hidden": False}}
```

安装方式：把 `.affpkg`（或 `.zip`）直接拖进管理器面板，或用面板上的「+包」。
安装/卸载/校验只由宿主 Python 做一份（`server/core/plugin_packs.py`），管理器只转发。

**装和用看 [`docs/install.md`](docs/install.md)**：解压发布包 → 跑 `install.ps1` → 桌面出现「Affinity 插件」→ 点开是面板。已在本机 Affinity V3 上跑通（面板、滤镜、随退）。

交付物是**插件**，不是脚本：

```
plugin/affinity-plugins.js   插件宿主（唯一要拷进 Affinity Scripts 目录的入口，单文件）
plugin/catalog.json          插件清单（加插件＝加一条，面板自动长出控件）
plugin/config/plugins.json   启停状态（Affinity 面板与 DSH 面板读写同一份）
server/effect_server.py      效果后端（27 滤镜风格 + 4 抠图模型 + /v1/plugins 管理口）
```

形态与契约见 `docs/plugin-design.md`；在 Affinity 里跑一遍的七步验收见 `docs/M2-acceptance.md`。
`scripts/affinity-fx-poc.js` 已降级为**通道验证材料**（不是交付形态）。

**现状【未验证】**：宿主脚本没在 Affinity 内执行过，7 条 SDK 假设（含清单/配置读写两条新增）待实测。

规划与决策依据：`../research/affinity-matting-plan.md`（§5 M1、§9 落地记录）；
需求原文：`../research/affinity-plugin-requirements.md`。

## 启动

```bash
cd affinity-plugin
python -X utf8 server/effect_server.py --port 8799
# 预热默认模型（可选，省掉第一次请求的 3-6s）
python -X utf8 server/effect_server.py --port 8799 --warm birefnet-general-lite
```

只监听 127.0.0.1。默认端口 8799，被占用会自动往后找（先探连接再绑定——Windows 的 SO_REUSEADDR 会让两个进程都「bind 成功」，只靠 bind 抛错判断不出占用）。实际端口写进 `config/endpoint.json`（或 `AFFINITY_PLUGIN_CONFIG` 同目录），插件入口读它。

打包：`packaging/install.py` → `AffinityPluginSetup.exe`（内含后端目录，产物 193MB）。`/v1/models` 不再 import rembg（改为直接查 `<REMBG_HOME>/models/<name>/<name>.onnx`），冷启动 0.2s；rembg 的 import 交给启动时的 warm 线程。

## 依赖与模型

- Python 依赖：`pip install -r requirements.txt`（Pillow / numpy / onnxruntime / rembg / opencv / pymatting）。
- 模型目录：用 `CUTOUT_MODELS_HOME` 指定（未设置时使用用户目录下的默认位置）。
- **绝不自动下载模型**；`GET /v1/models` 会列每个模型的 `on_disk` / `license` / `commercial_ok`，
  未下载或非商用的模型在 `/v1/auto?model=` 里会被明确拒绝（400 + 原因）。
- 抠图工具链是**外部可选依赖**（cutout.py / selectcut.py / sam2_engine.py），路径由 `AFFINITY_FX_TOOLS_DIR` 指定；
  不设置时抠图相关接口返回“未配置”，其余功能不受影响。一格滤镜模块同理，用 `AFFINITY_FX_GEWAI_DIR` 指定。
  **只 import、不改它们、不复制源码**（单一真源）。

## 端点

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/health` | 服务/队列/目录状态 |
| GET | `/v1/ping` | 插件侧连通性探测（不排队、不碰模型） |
| GET | `/v1/models` | 模型清单（on_disk / license / commercial_ok / auto_order） |
| GET | `/v1/fx` | 滤镜目录（27 styles + 5 halftone + planned 四项） |
| GET | `/v1/plugins` | 插件清单 + 启停状态（`items[]` 含 available/enabled/params） |
| POST | `/v1/plugins` | JSON `{"enabled":{pluginId:bool}}` → 原子写 `config/plugins.json`；未知 id=400、未实现强制 false、非 JSON=415 |
| POST | `/v1/auto` | 整图抠图，body=图片字节。`?model=auto&alpha=decontaminate&trim=0&max_side=0&format=png\|json` |
| POST | `/v1/select/preview` | 点选预览，`?clicks=x,y,label;...&box=x0,y0,x1,y1&engine=sam2\|soft\|grab&iters=6` → meta(fg_pct/bbox/iou) + mask_b64 |
| POST | `/v1/select/commit` | 点选落地 → RGBA PNG（或 `format=json` 带 png_b64+mask_b64） |
| POST | `/v1/fx/style/<name>` | `?ppm=11.811&scale=down\|none&ref_side=1600&spec={"blur":2.2}` |
| POST | `/v1/fx/halftone/<dot\|color\|line\|radial\|pen>` | `?params={"spacing_mm":4,"angle":45,"pixels_per_mm":6}` |
| POST | `/v1/batch` | JSON `{"images":[b64,...],"model":"auto","alpha":"straight"}` |
| GET | `/v1/jobs/<id>` / `/v1/jobs/<id>/result` | 异步作业轮询/取结果（任意 POST 加 `?async=1`） |

### 文件通道（给 Affinity 插件用，M2 起）

SDK 的 `HttpRequest` **没有设置请求体的 API**（`JSLib/network.js` 实证），插件发不了像素。
两边同机，所以插件把像素写成 raw 文件、用 GET 传路径，服务读文件、写 PNG 回来：

| GET | 参数 | 说明 |
|---|---|---|
| `/v1/file/auto` | `in,out,w,h,fmt=rgba\|rgb\|gray,model,alpha,trim,max_side` | 读 raw（或任意图片路径）→ 抠图 → 写 PNG |
| `/v1/file/fx/style` | 同上 + `name,ppm,scale,ref_side,spec` | 一格滤镜 |
| `/v1/file/fx/halftone` | 同上 + `kind,params` | 半调 |
| `/v1/file/select/commit` | `in,out,w,h,fmt,clicks,box,engine,iters,mask_out` | 点选抠图落地 |

fmt=rgba 时 `in` 必须是紧密排列的 8bit 通道、行序自上而下、无行对齐；尺寸不符直接 400
（不拿半张图去算）。输出固定 PNG，插件用 `Bitmap.loadFromFile` 吃。

Content-Type 必须是 `image/*` 或 `application/octet-stream`（`/v1/batch` 用 `application/json`）；
坐标一律是**原图像素**。

### 示例

```bash
curl -X POST --data-binary @photo.jpg -H "Content-Type: image/jpeg" \
  -o cut.png "http://127.0.0.1:8799/v1/auto?model=birefnet-general-lite&alpha=decontaminate"

curl -X POST --data-binary @photo.jpg -H "Content-Type: image/jpeg" \
  -o preview.json "http://127.0.0.1:8799/v1/select/preview?clicks=1300,900&engine=sam2"

curl -X POST --data-binary @photo.jpg -H "Content-Type: image/jpeg" \
  -o flat.png "http://127.0.0.1:8799/v1/fx/style/flat?ppm=11.811&spec=%7B%22levels%22%3A4%7D"
```

## 三条容易踩的口径（已写进代码，改之前先读）

1. **ppm = 每毫米像素数**，不是 DPI。300dpi ≈ 11.811。按 300 传会让网点放大约 25 倍。
2. **12 个素描族滤镜靠 `spec["kind"]` 分派**，服务端自动按滤镜名注入；绕过它会 500。
3. **一格渲染器的空间常数按 ~1500px 调**：`scale=down`（默认）先降到 1600px 渲染再放回，
   `scale=none` 原尺寸直渲（细节保留、风格变弱）。响应头 `X-Affinity-Scale` 会回报实际口径。

## 测什么

```bash
python -X utf8 tests/smoke_server.py      # 20 项 HTTP 冒烟（自起进程、真请求；插件启停写临时配置）
python -X utf8 tests/bench_real.py        # 真图计时，产物落 ../tmp/m1_out/
python -X utf8 tests/fx_audit.py          # 27 个滤镜强度体检 + contact sheet
```

当前状态：**20/20 PASS**（2026-12-15，含 4 项文件通道 + 1 项 ping + 1 项插件清单/启停）。MAD 极低的 watercolor/softBlack 是上游本来就这么轻，不是故障。

## 明确没做

- 插件宿主（`plugin/affinity-plugins.js`）**未在 Affinity 内执行过**；7 条 SDK 假设待实测，
  见 `docs/M2-acceptance.md` §4【未验证】。服务端侧（含文件通道与插件启停）已回归通过。
- 没有真正的「装载机制」：Affinity 不扫描目录自动加载插件，运行入口脚本＝打开插件面板。
- 插件市场/远程分发未做；清单与配置是本机 JSON。
- `/v1/fx` 里 planned 四项（contour / glow-edges / glass / path-blur）未实现，调用 404，不假成功。
- 不自动启动、不自动下载、不并发推理（单 worker 串行队列）；模型切换丢弃旧会话。
- 进度反馈只有 `?async=1` + 轮询，没有百分比。

## 安全边界（本地服务的最小防线）

只绑 127.0.0.1；带 `Origin` 的跨站浏览器请求默认 403（设 `AFFINITY_FX_TOKEN` 并用
`X-Affinity-Token` 才放行）；二进制端点强制非简单 Content-Type（跨站需预检）。
【推测】这挡住了网页偷调，但挡不住本机其它进程——本地服务的固有边界，插件侧不要把它当公网安全级设计。
