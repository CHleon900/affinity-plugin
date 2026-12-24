'use strict';
// daemon-ignite.js — 静默点火：给 MCP execute_script 用的薄壳。
// 作用：先置 __AFF_DAEMON_QUIET（跳过 app.alert 模态框），再加载常驻轮询脚本本体。
// 人在「脚本库」里点 affinity-daemon.js 时仍走带提示的路径，两者逻辑完全一致。
try { globalThis.__AFF_DAEMON_QUIET = true; } catch (e) {}
try {
    require('D:/02-Projects/dshplace/affinity-plugin/plugin/affinity-daemon.js');
} catch (e) {
    console.log('IGNITE FAIL: ' + String(e && e.message ? e.message : e));
}
console.log('IGNITE OK quiet=true');
