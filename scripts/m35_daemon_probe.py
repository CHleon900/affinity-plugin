#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""m35_daemon_probe.py — M3.5 daemon 邮箱的探针 / 模拟管理器。

用法（端口从 plugin/config/endpoint.json 读）：
  python scripts/m35_daemon_probe.py state
  python scripts/m35_daemon_probe.py send noop
  python scripts/m35_daemon_probe.py send fx {"filter":"watercolor","intensity":60}
  python scripts/m35_daemon_probe.py wait 3 [timeout_s]
  python scripts/m35_daemon_probe.py watch [seconds]

send 模拟的是「管理器」那一侧：POST /v1/daemon/send。
wait 轮询 /v1/daemon/state 直到该 id 的 item 变 done。
"""
import json
import os
import sys
import time
import urllib.parse
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EP = os.path.join(ROOT, "plugin", "config", "endpoint.json")


def _base():
    with open(EP, "r", encoding="utf-8") as f:
        port = json.load(f)["port"]
    return "http://127.0.0.1:%d" % port


def _get(path):
    with urllib.request.urlopen(_base() + path, timeout=60) as r:
        return json.loads(r.read().decode("utf-8"))


def _post(path, body):
    data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(_base() + path, data=data,
                                  headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read().decode("utf-8"))


def cmd_state():
    print(json.dumps(_get("/v1/daemon/state"), ensure_ascii=False, indent=1))


def cmd_send(argv):
    cmd = argv[0] if argv else "noop"
    args = json.loads(argv[1]) if len(argv) > 1 else {}
    print(json.dumps(_post("/v1/daemon/send", {"cmd": cmd, "args": args}),
                     ensure_ascii=False))


def cmd_wait(argv):
    i = int(argv[0])
    timeout = float(argv[1]) if len(argv) > 1 else 30.0
    t0 = time.time()
    while time.time() - t0 < timeout:
        st = _get("/v1/daemon/state")
        for it in st.get("items", []):
            if it.get("id") == i:
                if it.get("state") == "done":
                    print(json.dumps(it, ensure_ascii=False, indent=1))
                    return
        time.sleep(0.5)
    print("timeout waiting for id", i)


def cmd_watch(argv):
    secs = float(argv[0]) if argv else 5.0
    t0 = time.time()
    while time.time() - t0 < secs:
        st = _get("/v1/daemon/state")
        print("alive=%s polls=%s lastPollAgoMs=%s pending=%s" % (
            st.get("alive"), st.get("polls"), st.get("lastPollAgoMs"), st.get("pending")))
        time.sleep(1.0)


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        return 1
    what = sys.argv[1]
    if what == "state":
        cmd_state()
    elif what == "send":
        cmd_send(sys.argv[2:])
    elif what == "wait":
        cmd_wait(sys.argv[2:])
    elif what == "watch":
        cmd_watch(sys.argv[2:])
    else:
        print(__doc__)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
