# v0.1.0

首个公开版本：管理器（Tauri 2 + WebView2 悬浮面板）+ 插件宿主 + 本地效果后端框架。

## 这个包能做什么

- 在 Affinity 里安装并运行插件面板（悬浮球 → 面板 → 效果落当前文档）
- 管理 `.affpkg` 插件包：拖拽安装 / 卸载 / 启停
- 16 个内置效果的参数、两段式预览（真正的滤镜库是闭源组件，见下）
- 抠图接口默认不打包模型，配置 `AFFINITY_FX_TOOLS_DIR` / `CUTOUT_MODELS_HOME` 后启用

## 安装

1. 下载 `AffinityPlugin-Setup-public.zip` 并解压到任意目录
2. 右键 `install.bat` → 以管理员身份运行（首次装 WebView2 运行时可能需要）
3. 桌面出现「Affinity 插件」快捷方式；在 Affinity 里运行 `plugin/affinity-plugins.js`

卸载：同目录 `uninstall.bat`。

## 关于滤镜库

PS 风格滤镜库（38 个滤镜）是闭源组件，不包含在这个公开包里，因此装完滤镜页为空。
其余功能不受影响；后续会提供经过编译保护（.pyd）的完整安装包。自己写滤镜见 `docs/install.md` 的插件包契约。

## 校验

```
AffinityPlugin-Setup-public.zip  63,721,205 bytes
SHA256  5057543D5177388FDF7991CAEFCF5335E5EA10D2650A7886DF5F1C7E4A7FA58C
```

## 已知限制

- 安装目录不能放在 `%TEMP%` 下（Windows 拒绝执行临时目录中的 exe）
- 未做代码签名，SmartScreen 会提示
- 插件面板需在 Affinity 内首次运行时手动允许脚本
