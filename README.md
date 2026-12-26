# Affinity 插件（v0.1.6）

给 **Affinity Photo / Designer 2（含 3.x CN）** 用的 Windows 插件：一个随 Affinity 自动启停的小管理器，
提供 **CAD 式实时快捷键提示条**、插件管理、滤镜库与两段式预览。

- 只支持 **Windows 10/11 64 位**；需要 WebView2（Win11 自带，Win10 一般已随 Edge 安装）
- 后端已打包，使用者**不需要装 Python、Node 或 Rust**
- 不写开机自启、不常驻后台：打开 Affinity 时自动跟着起来，关掉 Affinity 约 1.3 秒内自动退出
- 大部分代码以 MIT 开源，见 [LICENSE](LICENSE)

---

## 一、下载（约 62 MB）

到 [Releases v0.1.6](https://github.com/CHleon900/affinity-plugin/releases/tag/v0.1.6)
下载唯一资产 **`AffinityPlugin-Setup-public.zip`**。

也可以直接用 PowerShell 下载（国内网络如中断，重跑一次即可）：

```powershell
Invoke-WebRequest -Uri "https://github.com/CHleon900/affinity-plugin/releases/download/v0.1.6/AffinityPlugin-Setup-public.zip" -OutFile "$env:TEMP\AffinityPlugin-Setup-public.zip"
Expand-Archive "$env:TEMP\AffinityPlugin-Setup-public.zip" -DestinationPath "$env:TEMP\AffinityPluginSetup" -Force
```

> 公开包**不含闭源滤镜包**，所以滤镜库默认是空的；这不影响快捷键提示、插件管理与自行导入 `.affpkg`。
> 想要第三方滤镜，见下面「装自己的滤镜包」。

## 二、安装（免管理员，三步）

1. 解压 zip，进入解压出来的目录
2. 双击 **`install.bat`**（默认装到 `%LOCALAPPDATA%\AffinityPlugin`）
3. 打开 Affinity —— 屏幕右下角出现圆形小球，就是装好了

安装器会接管开始菜单 / 桌面 / 任务栏固定里的 **Affinity 快捷方式**，让它先拉起本插件再打开 Affinity；
不写 Windows 登录启动项。详细参数与步骤见 [docs/install.md](docs/install.md)。

| 想做的事 | 命令 |
|---|---|
| 换安装目录 | `install.bat -Target "D:\AI AGENT\AffinityPlugin"` |
| 只装不启动 | `install.bat -NoStart` |
| 卸载 | 安装目录里的 `uninstall.bat`（还原快捷方式并删安装目录与配置） |

## 三、用起来

### 1. 快捷键提示条（R5）

在 Affinity 前台操作时，软件下方实时显示 **与当前操作相关的 2 条官方快捷键**
（例如画完一笔显示撤销、选中图层后显示新建图层/复制、缩放视图后显示适应/100%）。

- 数据来源：Affinity 官方帮助页的 **505 条快捷键**（Photo 261 + Designer 244），存在
  [`manager/ui/data/shortcuts.json`](manager/ui/data/shortcuts.json)，开源可查
- 按操作实时挑键：`manager/ui/shortcuts.js` 的 `OP_RULES` 与 `officialMatches()`；
  实时信号来自撤销历史上一步的动作名与当前工具、选中图层
- **提示条只显示 Affinity 软件自身的快捷键**，不显示插件面板的键
- **`Ctrl+Alt+P`** 是本管理器自己注册的全局热键，用于唤出 / 收起插件面板；它不在 505 条里，也不在提示条里

### 2. 插件面板

点右下角小球展开，三个页签：**插件 / 滤镜库 / 设置**。
滤镜库里点滤镜 → 调参数 → 回车应用；预设可以存成自己的。

### 3. ASCII 矢量生成器（独立插件 `ascii.studio`）

「滤镜库」页签第一条分组拨片 **独立插件** 里，点 **ASCII 矢量生成器**：先在 Affinity 里选中图片或像素图层，
选 5 种模式之一（字符化 / 点阵织纹 / 浮点 / 字符线描 / 线框）与 4 种配色（原色/黑白 × 透明/深底），
调好网格列数等参数，点「生成矢量」即可在文档中得到**可编辑的矢量分组**（不是像素滤镜，也不并入现有滤镜链）。
重跑会替换上一次的结果；算法与内置 8×8 点阵字形（43 字符 / 30 级灰阶用字）全部开源，不依赖系统字体。
（首次使用需在 Affinity「窗口 ▸ 脚本 ▸ 脚本库」里运行一次 `plugin/affinity-daemon.js` 以启用脚本通道。）

### 4. 装自己的滤镜包（.affpkg）

把 `.affpkg`（本质是 zip）拖进面板，或用面板上的「+ 包」。
包结构：`manifest.json` + `lib/…`；最小 manifest 见下方「开发者」。
安装包也会在 `packs\` 里留一份原件，方便卸载后拖回去。

## 四、出问题看哪里

| 现象 | 检查 |
|---|---|
| 打开 Affinity 没出现小球 | 是否从被接管的快捷方式启动；面板「设置 → 随 Affinity 启动」重新接管一次；Pogget 等桌面整理工具重排过图标时同样如此 |
| 后端没起来 | `%LOCALAPPDATA%\AffinityPlugin\app\logs\backend.out.log` / `backend.err.log` |
| 端口/位置配置 | `%APPDATA%\com.leon.affinity-plugin-manager\`（`plugin-root.txt`、`auto-exit.txt`） |
| 后端健康自检 | 浏览器打开 `http://127.0.0.1:8800/health` |

---

## 五、开发者（源码与构建）

```powershell
# 1) 后端（只监听 127.0.0.1；端口被占自动顺延，实际端口写进 config/endpoint.json）
python -X utf8 server/effect_server.py --port 8799

# 2) 管理器（需要 Rust + Node）
cd manager/src-tauri
cargo build --release

# 3) 打包安装器
powershell -ExecutionPolicy Bypass -File packaging/build_runtime.ps1
powershell -ExecutionPolicy Bypass -File packaging/build_package.ps1
```

可选环境变量：`AFFINITY_FX_TOOLS_DIR`（外部抠图工具目录）、`AFFINITY_FX_GEWAI_DIR`（外部一格滤镜模块目录）、
`CUTOUT_MODELS_HOME`（抠图模型目录）、`AFFINITY_PLUGIN_ROOT`（插件根目录）、
`AFF_ANCHOR_LOG`（锚点日志）、`AFF_TOOL_SIG_POLL=0`（关掉签名轮询）。

### .affpkg 契约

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

entry 模块导出 `FILTERS = {"myFilter": lambda image, params: image}`（`PIL.Image`）与 `META` 描述参数。

## 六、开源边界与商用提醒

- 本仓 MIT；闭源滤镜包源码与本体在同级私有目录 `../affinity-plugin-closed`，**不在公开仓**
- 505 条快捷键来自 Affinity 官方帮助页；Affinity 是 Serif 的商标，本插件与 Serif 无隶属或背书关系
- 商用前请自行核对 `packaging/EULA.txt` 与 MIT 措辞的一致性，以及 `ps-filter/` 下的示例版权声明
