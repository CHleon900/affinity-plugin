# 安装与使用（v0.1.6）

## 1. 下载

到 [Releases v0.1.6](https://github.com/CHleon900/affinity-plugin/releases/tag/v0.1.6)
下载 **`AffinityPlugin-Setup-public.zip`**（约 62 MB，内含已打包好的后端，不需要另装 Python）。

```powershell
Invoke-WebRequest -Uri "https://github.com/CHleon900/affinity-plugin/releases/download/v0.1.6/AffinityPlugin-Setup-public.zip" -OutFile "$env:TEMP\AffinityPlugin-Setup-public.zip"
Expand-Archive "$env:TEMP\AffinityPlugin-Setup-public.zip" -DestinationPath "$env:TEMP\AffinityPluginSetup" -Force
```

## 2. 安装（免管理员）

进解压目录，双击 **`install.bat`**（等价于 `powershell -ExecutionPolicy Bypass -File install.ps1`）。

默认装到 `%LOCALAPPDATA%\AffinityPlugin`，完成后自动启动管理器。可加参数：

| 参数 | 作用 |
|---|---|
| `-Target D:\Somewhere\AffinityPlugin` | 换安装目录 |
| `-NoStart` | 只装不启动 |

安装器做的事：
1. 停掉同目录正在跑的管理器（只停同一路径的，不误杀开发实例）
2. 铺 `affinity-plugin-manager.exe`、`app\`（前端 + 后端运行时）、`packs\` 与说明/许可文件
3. 写目录钉子 `%APPDATA%\com.leon.affinity-plugin-manager\plugin-root.txt`（不带 BOM）与 `auto-exit.txt=1`
4. 接管开始菜单 / 桌面 / 任务栏固定里的 Affinity 快捷方式（原 `.lnk` 备份为 `*.affplugin-bak`）
5. 启动管理器（隐藏窗口）

**不写 Windows 登录启动项**：随 Affinity 启停，不打开 Affinity 时不在后台占用。

## 3. 使用

- **随软件启动**：从被接管的 Affinity 快捷方式打开 Affinity，右下角出现圆形小球；关掉 Affinity 后约 1.3 秒内管理器、后端与端口一起退出。
- **快捷键提示条**：在 Affinity 前台操作时，软件下方实时显示与当前操作相关的 2 条 **Affinity 官方快捷键**（来自官方 505 条：Photo 261 + Designer 244）。提示条只显示软件自身的键；`Ctrl+Alt+P` 是管理器自注册的热键，用于唤出/收起插件面板，不在提示条中。
- **插件面板**：点小球展开，三页签「插件 / 滤镜库 / 设置」；滤镜库点滤镜 → 调参数 → 回车应用。
- **ASCII 矢量生成器**：在「滤镜库」页签的「独立插件」分组里；选中图片图层后选 5 种模式与 4 种配色，点「生成矢量」得到可编辑矢量分组。首次使用需在 Affinity「窗口 ▸ 脚本 ▸ 脚本库」运行一次 `plugin/affinity-daemon.js`。
- **装自己的插件包**：把 `.affpkg`（或 `.zip`）拖进面板，或用「+ 包」。公开安装包不含闭源滤镜包，所以滤镜库默认空，自行导入即可。

## 4. 卸载

双击安装目录里的 `uninstall.bat`：停进程、还原 Affinity 快捷方式、删安装目录与配置目录。

## 5. 写自己的插件包

一个 Python 模块 + `manifest.json`，打成 zip 改后缀 `.affpkg`，拖进面板即装：
`manifest.json` 写 `schema/id/name/version/entry/api/provides.pixel_filters`，
entry 模块导出 `FILTERS` 与 `META`。详见根目录 [README.md](../README.md)。

## 6. 从源码跑（可选）

```powershell
python -X utf8 server/effect_server.py --port 8799
# 需要装依赖：pip install -r requirements.txt；构建管理器另需 Rust 与 Node
cd manager/src-tauri && cargo build --release
# 自制安装包：packaging/build_runtime.ps1 → packaging/build_package.ps1
```

## 7. 环境变量

| 变量 | 作用 |
|---|---|
| `AFFINITY_FX_TOOLS_DIR` | 外部抠图工具目录 |
| `AFFINITY_FX_GEWAI_DIR` | 外部一格滤镜模块目录 |
| `CUTOUT_MODELS_HOME` | 抠图模型目录（默认用户目录下） |
| `AFFINITY_PLUGIN_ROOT` | 插件根目录（安装时自动注入） |
| `AFF_ANCHOR_LOG` | 锚点/随宿主退出日志 |
| `AFF_TOOL_SIG_POLL` | 设 `0` 关闭签名轮询 |

## 8. 排障

- **滤镜库是空的**：公开包不含闭源滤镜包，拖入自己的 `.affpkg` 即可
- **小球不出现**：确认从被接管的 Affinity 快捷方式启动；可在设置里重新点「随 Affinity 启动」接管
- **后端没起来**：看 `%LOCALAPPDATA%\AffinityPlugin\app\logs\backend.out.log` / `backend.err.log`，常见原因是 8800 端口被占
- **自检**：浏览器打开 `http://127.0.0.1:8800/health`，能返回 JSON 即后端正常
