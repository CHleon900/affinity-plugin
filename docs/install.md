# 安装与使用

## 1. 安装（不需要管理员）

从本仓的 **Releases** 页下载 `AffinityPlugin-Setup.zip`（含已编译的后端运行时，不需要装 Python），解压到任意目录，然后在该目录里：

```powershell
powershell -ExecutionPolicy Bypass -File install.ps1
```

默认装到 `%LOCALAPPDATA%\AffinityPlugin`（想换位置加 `-Target D:\Somewhere\AffinityPlugin`）。

安装器做的事：

1. 停掉同目录正在跑的管理器（只停这个目录里的，不会误杀别的）；
2. 把文件铺到安装目录（`app\` 是后端与静态资源，`packs\` 是插件包）；
3. 在桌面和开始菜单建「Affinity 插件」快捷方式；
4. 起管理器面板。加 `-NoStart` 则只装不启动。

## 2. 用

**面板**：运行「Affinity 插件」快捷方式，会出现一个悬浮球，点开是面板。左边是滤镜库，右边是参数。

**装滤镜包**：把 `.affpkg`（或 `.zip`）直接拖进面板，或用面板上的「+ 包」。装完立刻出现在滤镜列表里，不用重启。

**关**：关面板窗口即退；后端跟着一起退，不留后台进程。

## 3. 卸载

安装目录里的 `uninstall.bat`（或在系统设置里卸载）。它删安装目录与快捷方式，不碰你的滤镜包文件。

## 4. 自己写滤镜

滤镜就是一个 Python 模块 + `manifest.json`，打成 zip 改名 `.affpkg`。契约见 README 的「插件包」一节。

写完可以直接拖进面板试，不用重启。

## 5. 从源码跑（开发用）

```powershell
python -X utf8 server/effect_server.py --port 8799
```

要装依赖先 `pip install -r requirements.txt`。管理器需要 Rust 与 Node：

```powershell
cd manager/src-tauri
cargo build --release
```

## 5.1 自己出安装包

```powershell
# 1) 打包后端运行时（需要 pip install pyinstaller）
powershell -ExecutionPolicy Bypass -File packaging/build_runtime.ps1
# 2) 组装安装目录（会读 manager 的 release 产物）
powershell -ExecutionPolicy Bypass -File packaging/build_package.ps1
```

第二步在没有闭源滤镜包时会照常完成，只是装完滤镜库为空——这正是本仓发布时的状态。
要带滤镜库，把闭源包放到同级目录 `../affinity-plugin-closed`，或用环境变量 `AFFINITY_PLUGIN_CLOSED` 指过去。

## 6. 环境变量（都可选）

| 变量 | 作用 |
|---|---|
| `AFFINITY_FX_TOOLS_DIR` | 外部抠图工具链目录；不设则抠图接口返回未配置 |
| `AFFINITY_FX_GEWAI_DIR` | 外部“一格”滤镜模块目录；不设则不启用 |
| `CUTOUT_MODELS_HOME` | 抠图模型目录；不设用用户目录下的默认位置 |
| `AFFINITY_PLUGIN_ROOT` | 插件根目录（管理器启动后端时会自动注入） |

## 7. 常见问题

- **滤镜库是空的**：没装滤镜包。把 `fx.gallery.affpkg` 拖进面板，或自己写一个。
- **面板打不开**：看 `%LOCALAPPDATA%\AffinityPlugin\logs\` 下的日志；常见原因是 8800 端口被别的程序占了。
- **后端起不来**：先 `curl http://127.0.0.1:8800/health`，能返回 JSON 就说明它在跑。
