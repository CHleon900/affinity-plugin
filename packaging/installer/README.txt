Affinity 插件 安装说明（v0.1.6）
==============================

一、安装
  双击 install.bat（无需管理员权限）。默认装到：
    %LOCALAPPDATA%\AffinityPlugin
  装完会自动启动管理器，并把 Affinity 的桌面快捷方式接管到本插件启动器；
  不写 Windows 登录启动项，不开 Affinity 时不常驻后台。

  想换目录：
    install.bat -Target "D:\AI AGENT\AffinityPlugin"
  想只装不启动：
    install.bat -NoStart

  下载与完整说明：
    https://github.com/CHleon900/affinity-plugin/releases/tag/v0.1.6

二、使用
  1) 打开 Affinity，屏幕右下角出现圆形小球（只在 Affinity 在前台时出现）；
  2) 点小球展开面板，三个页签：插件 / 滤镜库 / 设置；
  3) 滤镜库里点任意滤镜 → 调参数 → 回车应用；预设可以存成自己的；
   4) 在 Affinity 里操作时，软件下方实时显示与当前操作相关的 2 条
      Affinity 官方快捷键（官方 505 条按操作挑选，只显示软件自身的键）；
      Ctrl+Alt+P 是插件面板的唤出/收起热键，不在提示条里。
   5) 滤镜库页签第一条「独立插件」分组里有 ASCII 矢量生成器：选中图片图层后
      选 5 种模式/4 种配色，点「生成矢量」得到可编辑矢量分组（首次需在 Affinity
      窗口 ▸ 脚本 ▸ 脚本库 运行一次 plugin/affinity-daemon.js）。

  关掉 Affinity 后小球消失，管理器与后端约 1.3 秒内自动退出（设置里可关）。

三、卸载
  双击 uninstall.bat：停进程、还原 Affinity 快捷方式、删安装目录与配置目录。

四、依赖与限制
  - 后端已打包（runtime\effect-server.exe），不需要另装 Python；
  - 公开安装包不含闭源滤镜包，滤镜库默认为空，可把 .affpkg 拖进面板自行安装；
  - 「抠图」类功能依赖本机模型与 cutout 工具链，安装包未包含，缺的时候面板会提示；
  - 只支持 Windows 10/11 64 位，需要 WebView2（Win11 自带，Win10 一般已随 Edge 安装）。

五、出问题看哪里
  %LOCALAPPDATA%\AffinityPlugin\app\logs\backend.out.log / backend.err.log
  %APPDATA%\com.leon.affinity-plugin-manager\   （开关与位置钉子）
