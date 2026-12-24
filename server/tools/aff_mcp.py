
import http.client, json, threading, queue, time, sys, os

HOST, PORT = "::1", 6767
PROTO = "2025-11-25"

class MCP:
    def __init__(self):
        self.conn = http.client.HTTPConnection(HOST, PORT, timeout=30)
        self.conn.request("GET", "/sse", headers={"Accept": "text/event-stream"})
        self.resp = self.conn.getresponse()
        self.endpoint = None
        while True:
            l = self.resp.fp.readline()
            if not l: raise RuntimeError("SSE closed before endpoint")
            s = l.decode("utf-8","replace").strip()
            if s.startswith("data:"):
                self.endpoint = s[5:].strip(); break
        self.q = queue.Queue()
        threading.Thread(target=self._reader, daemon=True).start()
        self.n = 0
        self.init()

    def _reader(self):
        while True:
            l = self.resp.fp.readline()
            if not l: return
            s = l.decode("utf-8","replace").strip()
            if s.startswith("data:"):
                try:
                    obj = json.loads(s[5:].strip())
                except Exception:
                    continue
                if isinstance(obj, dict): self.q.put(obj)

    def _post(self, payload):
        body = json.dumps(payload)
        c = http.client.HTTPConnection(HOST, PORT, timeout=30)
        c.request("POST", self.endpoint, body=body, headers={"Content-Type":"application/json"})
        r = c.getresponse(); r.read()
        return r.status

    def rpc(self, method, params=None, timeout=120):
        self.n += 1; mid = self.n
        self._post({"jsonrpc":"2.0","id":mid,"method":method,"params":params or {}})
        t0 = time.time()
        while time.time()-t0 < timeout:
            try: m = self.q.get(timeout=1)
            except queue.Empty: continue
            if m.get("id") == mid: return m
        raise TimeoutError("no response for " + method)

    def init(self):
        r = self.rpc("initialize", {"protocolVersion":PROTO,"capabilities":{},
                                    "clientInfo":{"name":"dsh-affinity","version":"0.1"}})
        self._post({"jsonrpc":"2.0","method":"notifications/initialized"})
        return r

    def call(self, name, args=None, timeout=180):
        r = self.rpc("tools/call", {"name":name,"arguments":args or {}}, timeout)
        if "error" in r: return {"__error__": r["error"]}
        res = r.get("result") or {}
        out = []
        import base64, datetime
        for c in res.get("content") or []:
            if c.get("type") == "text":
                out.append(c.get("text"))
            elif c.get("type") == "image":
                d = c.get("data") or ""
                ext = "png" if "png" in (c.get("mimeType") or "") else "jpg"
                p = os.environ.get("AFF_IMG_OUT") or ("D:/02-Projects/dshplace/affinity-plugin/tmp/mcp_img_%s.%s" % (datetime.datetime.now().strftime("%H%M%S"), ext))
                with open(p, "wb") as fh:
                    fh.write(base64.b64decode(d))
                out.append("[image saved] " + p + " bytes=" + str(len(d)))
            else:
                out.append("<%s>" % c.get("type"))
        return {"isError": res.get("isError"), "text": "\n".join(out), "raw": res}

def main():
    cmd = sys.argv[1] if len(sys.argv)>1 else "tools"
    m = MCP()
    if cmd == "tools":
        r = m.rpc("tools/list")
        for t in (r.get("result") or {}).get("tools") or []:
            print("-", t["name"])
    elif cmd == "call":
        name = sys.argv[2]; args = json.loads(sys.argv[3]) if len(sys.argv)>3 else {}
        r = m.call(name, args)
        print(json.dumps({k:v for k,v in r.items() if k!="raw"}, ensure_ascii=False)[:20000])
    elif cmd == "raw":
        name = sys.argv[2]; args = json.loads(sys.argv[3]) if len(sys.argv)>3 else {}
        r = m.call(name, args)
        print(json.dumps(r["raw"], ensure_ascii=False)[:8000])
    elif cmd == "script":
        m.call("read_sdk_documentation_topic", {"filename": "preamble"})
        src = open(sys.argv[2], encoding="utf-8").read()
        r = m.call("execute_script", {"script": src} if True else {})
        print(json.dumps({k:v for k,v in r.items() if k!="raw"}, ensure_ascii=False)[:20000])
    else:
        print("unknown cmd", cmd)

main()
