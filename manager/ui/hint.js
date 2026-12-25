/* 提示条窗口（Affinity 内部下方）：只写「真的能按」的键，等宽键帽 + 说明。 */
(function () {
  const TA = window.__TAURI__;
  const ctxEl = document.getElementById("ctx");
  const sepEl = document.getElementById("sep");
  const keysEl = document.getElementById("keys");
  const strip = document.getElementById("strip");
  const MAXW = 560;
  let lastW = 0;
  function draw(p) {
    const ctx = (p && p.ctx) || "";
    const items = Array.isArray(p && p.items) ? p.items : [];
    ctxEl.textContent = ctx;
    ctxEl.hidden = !ctx;
    sepEl.hidden = !ctx || !items.length;
    keysEl.textContent = "";
    for (const raw of items) {
      const it = String(raw);
      const i = it.indexOf("=");
      const key = i < 0 ? it : it.slice(0, i);
      const label = i < 0 ? "" : it.slice(i + 1);
      const pair = document.createElement("span");
      pair.className = "pair";
      const k = document.createElement("kbd");
      k.textContent = key;
      pair.appendChild(k);
      if (label) { const l = document.createElement("span"); l.className = "lbl"; l.textContent = label; pair.appendChild(l); }
      keysEl.appendChild(pair);
    }
    /* 量自然宽度：clone 一份按内容排版（不动可见的那条，避免闪），用来定窗宽 + 判断是否放得下。
       硬上限 560 CSS px —— 超过就丢最后一条键，宁可少给一条，也不要右边被裁掉。 */
    const natW = () => {
      const probe = strip.cloneNode(true);
      probe.classList.remove("empty");
      probe.style.cssText = "position:fixed;left:-9999px;top:0;width:max-content;height:40px;";
      document.body.appendChild(probe);
      const w = Math.ceil(probe.getBoundingClientRect().width);
      probe.remove();
      return w;
    };
    let guard = 0;
    while (keysEl.lastChild && natW() > MAXW && guard++ < 4) keysEl.removeChild(keysEl.lastChild);
    const want = Math.max(240, Math.min(MAXW, natW()));
    if (Math.abs(want - lastW) > 6) { lastW = want; TA.core.invoke("hint_width_set", { w: want }).catch(() => {}); }
    strip.classList.toggle("empty", !ctx && !items.length);
  }
  TA.core.invoke("hint_get").then(draw).catch(() => {});
  TA.event.listen("hint-changed", (e) => draw(e.payload));
  // 兜底轮询：开机时主窗 hint_set 可能早于本页监听器挂上，事件会丢；每 600ms 拉一次，没变就不重绘。
  let last = "";
  function apply(p) {
    const s = JSON.stringify(p || {});
    if (s === last) return;
    last = s;
    draw(p);
  }
  TA.core.invoke("hint_get").then(apply).catch(() => {});
  TA.event.listen("hint-changed", (e) => apply(e.payload));
  setInterval(() => { TA.core.invoke("hint_get").then(apply).catch(() => {}); }, 600);
})();
