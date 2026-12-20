// page_fail.js: first script of the editor page and of the frame of the 3D preview. A script error or a request that fails is
// said in the page, with what to do when the code changed (bim2osm.board_server.fail_script), never an endless "Loading".
(() => {
  const F = /*fail*/null;
  let leaving = false, box = null;
  addEventListener("pagehide", () => { leaving = true; });
  window.PAGE_VERSION = F.version;
  window.showFail = async (error, what) => {
    if (leaving || box) return;  // the first one is the cause
    const text = [what, (error && error.message) || String(error || "")].filter(Boolean).join(": "), head = showFail.ready ? F.page : F.load;
    box = document.createElement("div"); box.id = "fail"; box.setAttribute("role", "alert");
    box.style.cssText = "position:fixed;z-index:60;top:58px;left:50%;transform:translateX(-50%);width:min(640px,calc(100% - 32px));max-height:60%;overflow:auto;background:#fff;color:#1d282e;" +
      "border:1px solid #c4161c;border-left-width:5px;border-radius:4px;padding:10px 40px 10px 14px;box-shadow:0 6px 24px #1d282e33;white-space:pre-line;overflow-wrap:anywhere;font-size:14px;line-height:1.45";
    const b = document.createElement("b"), p = document.createElement("div"), x = document.createElement("button");
    b.textContent = head; p.textContent = text; x.textContent = "×"; x.setAttribute("aria-label", F.close);
    x.style.cssText = "position:absolute;top:6px;right:8px;border:0;background:none;font-size:18px;cursor:pointer"; x.onclick = () => { box.remove(); box = null; };
    box.append(b, p, x); (document.body || document.documentElement).append(box);
    const hint = document.getElementById("hint"); if (hint && !showFail.ready) hint.hidden = true;  // no "Loading…" behind it
    if (parent !== window) parent.postMessage({bim2osm: "failed"}, location.origin);
    try { const v = await (await fetch("/api/version")).json();
      if (v.loaded !== F.version || v.disk !== F.version) p.textContent = F.restart + "\n" + text; }
    catch (e) { p.textContent = F.gone + "\n" + text; }
  };
  addEventListener("error", e => {
    const t = e.target;
    if (t && t !== window) { if (t.tagName === "SCRIPT") showFail(new Error(t.getAttribute("src")), F.script); return; }
    if (/^ResizeObserver loop/.test(e.message || "")) return;  // not an error: the browser says it left a notification for later
    showFail(e.error || new Error(e.message)); }, true);
  addEventListener("unhandledrejection", e => showFail(e.reason));
})();
