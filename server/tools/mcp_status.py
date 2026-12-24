# -*- coding: utf-8 -*-
"""MCP 最小探针：连上 Affinity 自带 MCP，打印版本/文档/工具数。

用法：python server/tools/mcp_status.py
注意：Affinity 必须已在运行；它只监听 IPv6 回环 ::1:6767。
"""
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from core.affinity_mcp import McpBridge, AffinitySession, probe  # noqa: E402


def main():
    p = probe()
    print('probe', p)
    if not p.get('listening'):
        print('Affinity 没在运行，或 6767 未监听')
        return 2
    t0 = time.time()
    s = AffinitySession()
    try:
        print('connect %.2fs' % (time.time() - t0))
        print('status', json.dumps(s.status(), ensure_ascii=False))
        b = s._bridge
        print('tools', len(b._rpc('tools/list').get('tools', [])))
        t1 = time.time()
        is_err, text, _ = b.call_tool('execute_script', {
            'script': "const {app}=require('/application.js');\n"
                      "const {Document}=require('/document.js');\n"
                      "console.log(JSON.stringify({version:app.version,docs:Document.all.length}));"})
        print('exec is_err=%s %.0fms %s' % (is_err, (time.time() - t1) * 1000, text.strip()))
    finally:
        s.close()
    return 0


if __name__ == '__main__':
    sys.exit(main())