// ---------- two stages in one page (board_stages.Board): which one is shown, closing F2.1, going back to it, closing F2.2
const esc = s => String(s ?? "").replace(/[<>&"]/g, c => ({"<": "&lt;", ">": "&gt;", "&": "&amp;", '"': "&quot;"})[c]);
const num = (v, d = 2) => v == null ? "—" : Number(v).toFixed(d);
function closedOutline() { return !!(ST && ST.stages && ST.stage === "outline" && ST.stages.closed); }  // F2.1 closed: its stage is read only
function renderStages() {
  const g = ST.stages; $("stages").hidden = !g; if (!g) return; p3Check();
  document.querySelector("header h1").hidden = true;
  const t1 = $("stage1"), t2 = $("stage2"); $("stage3").title = tx("for.preview"); const open = g.rooms_open || (g.closed && g.missing_proposals.length > 0);
  t1.classList.toggle("on", ST.stage === "outline"); t1.classList.toggle("ap", g.closed);
  t2.classList.toggle("on", ST.stage === "rooms"); t2.classList.toggle("lock", !open); t2.classList.toggle("ap", !!(g.rooms_left && !g.rooms_left.length));
  t1.title = tx("for.outline"); t2.title = tx("for.rooms") + (open ? "" : " · " + tx("stage2.locked"));
  const left = g.not_approved.length;
  $("close21").hidden = g.closed || ST.stage !== "outline"; $("close21").disabled = left > 0;
  $("close21").title = left ? tx("left", {levels: g.not_approved.join(", ")}) : tx("close21.tip");
  $("reopen21").hidden = !(g.closed && ST.stage === "outline");
  const rl = g.rooms_left || [];  // Close F2.2 (format 1): in the rooms stage, where Close F2.1 sits in the outlines
  $("close22").hidden = !(g.format1 && g.rooms_open && ST.stage === "rooms"); $("close22").disabled = rl.length > 0;
  $("close22").title = rl.length ? tx("left", {levels: rl.join(", ")}) : g.closed22 ? tx("close22.tip.again") : tx("close22.tip");
}
async function switchStage(stage) {
  if (dlgBusy) return; if (S.busy) return toast(tx("later.busy"), true); const g = ST.stages;
  if (S.preview && (stage !== "rooms" || g.rooms_open)) { showPreview(false); if (S.stage === stage) return render(); }
  if (S.stage === stage) return;
  if (stage === "rooms" && !g.rooms_open) {
    if (g.closed && g.missing_proposals.length) return askProposals(g.missing_proposals);
    S.notice = () => { const n = ST.stages.not_approved, first = ST.levels.find(l => n.includes(l.name));
      return ST.stages.closed || ST.stage !== "outline" ? (S.notice = null) : {notice: true, text: tx(n.length ? "rooms.locked" : "rooms.locked.ready", {levels: n.join(", ")}), btn: n.length ? tx("goto", {level: n[0]}) : tx("close21"),
        go: () => { S.notice = null; if (!n.length) return askClose(); S.level = first.name; S.sel = []; drawTabs(); render(); }}; };
    render(); return flashLock(); }
  await loadStage(stage); }
async function loadStage(stage) {
  const was = S.stage, want = S.level;
  $("hint").className = "mode"; $("hint").textContent = tx("loading");
  if (S.preview) { S.preview = false; $("p3").hidden = true; document.body.classList.remove("preview"); $("stage3").classList.remove("on"); }
  forget(); S.stage = stage; S.busy = true; S.mouse = null; let j;  // the plan is another one
  try { j = await api("/api/state"); } catch (e) { S.stage = was; toast(e.message, true); } finally { S.busy = false; }
  const lost = forget(); if (!j) return render(); if (lost) toast(tx("later.gone"), true);  // done on the plan that went
  ST = keepAxes(j); S.stage = ST.stage; S.notice = null; S.sel = []; S.mode = null; S.m = {}; S.hover = null; S.check = null; S.markAt = null; if (S.meas) S.meas = null;
  $("check").classList.remove("on");
  const here = ST.levels.find(l => l.name === want) || ST.levels.find(l => l.base === (S.base || want)) || ST.levels[0];
  S.level = here.name;
  const u = new URL(location.href); u.searchParams.set("stage", S.stage); history.replaceState(null, "", u);
  enterStage(); drawTabs(); render(); }

// ---------- dialog
let dlgBusy = false;
function dialog(title, html, buttons, focus = -1) {  // buttons: [label, class, handler]; the handler may leave the dialog open; focus: which one Enter presses
  $("dlgt").textContent = title; $("dlgb").innerHTML = html; $("dlgf").innerHTML = "";
  buttons.forEach(([label, cls, fn]) => { const b = document.createElement("button"); b.className = cls; b.textContent = label; b.onclick = fn; $("dlgf").appendChild(b); });
  $("dlg").hidden = false; const on = [...$("dlgf").children].at(focus); if (on) on.focus(); }
function closeDialog() { $("dlg").hidden = true; }
const workRow = r => `<tr><td>${esc(r.level)}</td><td class="n">${r.steps}</td><td>${r.approved ? "✓" : ""}</td>`;
async function askClose() {
  let p; try { p = await api("/api/close"); } catch (e) { return toast(e.message, true); }
  const obs = Object.entries(p.observations);
  const gone = p.rooms.filter(r => r.changed), loss = p.loss;
  let h = !p.rooms.length ? "" : gone.length ? `<p id="loss" class="warn">${tx("close.changed", {levels: esc(gone.map(r => r.level).join(", ")), n: gone.length, all: p.rooms.length})} ` +
    tx(loss.steps ? "close.loss" : "close.noloss", {list: esc(gone.map(r => `${r.level}: ${r.steps}`).join(", ")), n: loss.steps, total: loss.total}) + "</p>" : `<p id="loss">${tx("close.same")}</p>`;
  h += `<table><tr><th>${tx("t.storey")}</th><th class="n">${tx("t.height")}</th><th class="n">${tx("t.planA")}</th><th class="n">${tx("t.outline")}</th><th class="n">${tx("t.change")}</th><th>${tx("t.verticals")}</th></tr>` +
    p.table.map(r => `<tr><td>${esc(r.level)}</td><td class="n">${num(r.height_m)}</td><td class="n">${num(r.area_A_m2)}</td><td class="n">${num(r.area_B_m2)}</td><td class="n${Math.abs(r.change) > 0.02 ? " warn" : ""}">${r.change >= 0 ? "+" : ""}${(r.change * 100).toFixed(2)} %</td><td>${esc(r.verticals)}</td></tr>`).join("") + "</table>";
  h += `<h3>${tx("obs")}</h3>` + (obs.length ? "<ul>" + obs.map(([lv, ms]) => ms.map(m => `<li><b>${esc(lv)}</b> ${esc(m)}</li>`).join("")).join("") + "</ul>" : `<p class="muted">${tx("none")}</p>`);
  if (p.rooms.length) h += `<h3>${tx("rooms.done")}</h3><table><tr><th>${tx("t.storey")}</th><th class="n">${tx("t.steps")}</th><th>${tx("t.approved")}</th><th>${tx("t.onclose")}</th></tr>` +
    p.rooms.map(r => workRow(r) + `<td class="${r.changed ? "warn" : ""}">${tx(r.changed ? "rooms.new" : "rooms.keep")}</td></tr>`).join("") +
    `</table><p class="muted">${tx("rooms.backup")}</p>`;
  if (p.model_check) h += `<p class="muted">${tx("p3.mc.close", p.model_check)}</p>`;
  if (p.blocking.length) h += `<p class="warn">${tx("blocking", {gates: esc(p.blocking.join(", "))})}</p>`;
  if (p.problems.length) h += `<p class="warn">${tx("b.problems", {list: esc(p.problems.join("; "))})}</p>`;
  h += `<p>${tx(p.rooms.length ? "close.what.again" : "close.what")}</p>`;
  dialog(tx("close.title"), h, [[tx("cancel"), "", closeDialog], [tx("close.ok"), "main", p.problems.length || p.blocking.length || p.not_approved.length ? closeDialog : () => startJob("/api/close")]], loss.ask ? 0 : -1);
  if (loss.ask) {  // much of the rooms goes: a second yes
    const ok = $("dlgf").lastElementChild, l = document.createElement("label"); l.className = "toggle"; ok.disabled = true;
    l.innerHTML = `<input type="checkbox" id="knowloss">${tx(loss.steps === 1 ? "close.know1" : "close.know", {n: loss.steps})}`;
    $("dlgf").prepend(l); $("knowloss").onchange = e => { ok.disabled = !e.target.checked; }; }
}
async function askClose22() {
  let p; try { p = await api("/api/close22"); } catch (e) { return toast(e.message, true); }
  const obs = Object.entries(p.observations);
  let h = `<table><tr><th>${tx("t.storey")}</th><th class="n">${tx("t.rooms")}</th><th class="n">${tx("t.steps")}</th><th>${tx("t.approved")}</th></tr>` +
    p.rooms.map(r => `<tr><td>${esc(r.level)}</td><td class="n">${r.rooms}</td><td class="n">${r.steps}</td><td>${r.approved ? "✓" : ""}</td></tr>`).join("") + "</table>";
  h += `<h3>${tx("obs")}</h3>` + (obs.length ? "<ul>" + obs.map(([lv, ms]) => ms.map(m => `<li><b>${esc(lv)}</b> ${esc(m)}</li>`).join("")).join("") + "</ul>" : `<p class="muted">${tx("none")}</p>`);
  if (p.model_check) h += `<p class="muted">${tx("p3.mc.close", p.model_check)}</p>`;
  if (p.not_approved.length) h += `<p class="warn">${tx("left", {levels: esc(p.not_approved.join(", "))})}</p>`;
  if (p.blocking.length) h += `<p class="warn">${tx("blocking", {gates: esc(p.blocking.join(", "))})}</p>`;
  if (p.problems.length) h += `<p class="warn">${tx("b.problems4", {list: esc(p.problems.join("; "))})}</p>`;
  if (p.approved22) h += `<p class="muted">${tx("close22.again", {revision: esc(p.approved22.revision), date: esc(p.approved22.date)})}</p>`;
  if (p.stale && p.stale.length) h += `<p class="warn">${tx("close22.stale", {gates: esc(p.stale.join(", "))})}</p>`;
  h += `<p>${tx("close22.what", {target: esc(p.target)})}</p><p class="muted">${tx("close22.programme")}</p>`;
  dialog(tx("close22.title"), h, [[tx("cancel"), "", closeDialog], [tx("close22.ok"), "main", p.problems.length || p.blocking.length || p.not_approved.length ? closeDialog : () => startJob("/api/close22")]]);
}
async function askReopen() {
  let p; try { p = await api("/api/reopen"); } catch (e) { return toast(e.message, true); }
  const some = p.rooms.filter(r => r.steps || r.approved);
  let h = `<p>${tx("reopen.what")}</p>`;
  h += some.length ? `<h3>${tx("reopen.lose")}</h3><table><tr><th>${tx("t.storey")}</th><th class="n">${tx("t.roomsteps")}</th><th>${tx("t.approved")}</th></tr>` + some.map(r => workRow(r) + "</tr>").join("") +
    `</table><p>${tx("reopen.only")}</p>` : `<p>${tx("reopen.nothing")}</p>`;
  if (p.stale.length) h += `<p class="muted">${tx("reopen.stale", {gates: esc(p.stale.join(", "))})}</p>`;
  h += `<h3>${tx("reopen.which")}</h3><div class="row">${p.levels.map(lv => `<label class="toggle"><input type="checkbox" name="rlv" value="${esc(lv)}" ${lv === S.level ? "checked" : ""}>${esc(lv)}</label>`).join(" ")}</div><p class="muted">${tx("reopen.which.s")}</p>`;
  dialog(tx("reopen21"), h, [[tx("cancel"), "", closeDialog], [tx("reopen21"), "main", async () => {
    const levels = [...document.querySelectorAll('#dlgb input[name="rlv"]:checked')].map(x => x.value);
    try { await api("/api/reopen", {levels}); } catch (e) { return toast(e.message, true); } closeDialog(); S.stage = null;
    if (levels.length && !levels.includes(S.level)) S.level = levels[0];
    await loadStage("outline"); toast(levels.length ? tx("reopen.done", {levels: levels.join(", ")}) : tx("reopen.none")); }]]);
}
function askProposals(levels) {
  dialog(tx("prop.title"), `<p>${tx("prop.what", {levels: esc(levels.join(", "))})}</p>`,
    [[tx("cancel"), "", closeDialog], [tx("prop.ok"), "main", () => startJob("/api/proposals")]]); }
async function startJob(url) {
  try { await api(url, {}); } catch (e) { return toast(e.message, true); } watchJob(); }
async function watchJob() {
  dlgBusy = true; let j;
  for (;;) {
    try { j = await api("/api/job"); } catch (e) { j = {state: "lost", steps: [], error: e.message}; }
    const c22 = j.what === "close22";
    if (j.state === "lost") { dialog(tx(c22 ? "close22" : "close21"), `<p class="warn">${tx("job.lost")}</p><pre>${esc(j.error)}</pre>`, [[tx("close"), "", closeDialog]]); dlgBusy = false; return; }
    const mark = {pending: "·", running: "…", done: "✓", skipped: "–", failed: "✖"};
    const list = `<ol class="job">` + j.steps.map(s => `<li class="${s.state}"><span>${mark[s.state]}</span>${esc(tx("job." + s.key))}${s.level ? " · " + esc(s.level) : ""}<small>${s.seconds != null ? s.seconds.toFixed(1) + " s" : ""}</small></li>`).join("") + "</ol>";
    if (j.state === "running") { dialog(tx(c22 ? "job22.running" : "job.running", {s: j.seconds}), list, []); await new Promise(r => setTimeout(r, 500)); continue; }
    dlgBusy = false;
    if (c22) {  // Close F2.2: the modeller stays in the rooms; the page says where the package is and the programme line
      const back = async () => { closeDialog(); S.stage = null; await loadStage("rooms"); }, r = j.result || {};
      if (j.state !== "done") { await back(); return dialog(tx("job22.failed"), `<p>${tx("job22.asbefore")}</p>${list}<pre class="err">${esc(j.error)}</pre>`, [[tx("close"), "main", closeDialog]]); }
      const h = list + `<p>${tx("job22.package")}: <code id="pkg22">${esc(r.package)}</code></p>` +
        `<p id="prog22">${r.programme ? tx("job22.programme") + ": " + esc(r.programme) : tx("job22.noprogramme")}</p>` +
        `<p class="muted">${tx("job22.review", {folder: esc(r.approved), feedback: esc(r.feedback)})}</p>`;
      return dialog(tx("job22.closed"), h, [[tx("close"), "main", back]]); }
    if (j.state === "done") { const r = j.result || {};
      let h = list + `<p>${tx("job.new")}: <b>${esc((r.changed || []).join(", ") || tx("job.none"))}</b>. ${tx("job.kept")}: <b>${esc((r.kept || []).join(", ") || tx("job.none"))}</b>.</p>`;
      const files = Object.entries(r.step_files || {});
      if (files.length) h += `<p>${tx("job.files")}</p><ul>${files.map(([lv, f]) => `<li><b>${esc(lv)}</b> ${r.lost_steps[lv]} · <code>${esc(f)}</code></li>`).join("")}</ul>`;
      if (r.undoable === false) h += `<p class="muted">${tx("job.done")}</p>`;
      const go = async () => { closeDialog(); S.stage = null; await loadStage("rooms"); };
      return dialog(tx("job.closed"), h, [[tx("job.go"), "main", go]]); }
    S.stage = null; await loadStage("outline");
    return dialog(tx("job.failed"), `<p>${tx("job.asbefore")}</p>${list}<pre class="err">${esc(j.error)}</pre>`, [[tx("close"), "main", closeDialog]]);
  }
}
// ---------- 3 · 3D preview: only to look; a page of its own (viewer3d/preview.html) in a frame
let p3key = null, p3view = null, p3sig = null;
// what the model check counts, in the label of the tab: once the preview was computed, until something is edited
const sigNow = () => [ST.stage, ST.steps.length, ST.steps.length && ST.steps[ST.steps.length - 1].at, ST.levels.map(l => l.approved), (ST.stages || {}).closed].join();
function p3Count(c) { const n = $("p3n"); p3sig = c ? {[ST.stage]: sigNow()} : null;
  n.innerHTML = c ? `<span class="f"> · ${tx("p3.mc.tab", {fix: c.fix, better: c.better})}</span><span class="c" title="${tx("p3.mc.tab", {fix: c.fix, better: c.better})}"> · ${c.fix} / ${c.better}</span>` : ""; }
function p3Check() { if (!p3sig) return; const g = p3sig[ST.stage]; if (g === undefined) p3sig[ST.stage] = sigNow(); else if (g !== sigNow()) p3Count(null); }
function showPreview(on) {
  if (dlgBusy || S.preview === on) return;
  const f = document.querySelector("#p3 iframe");
  if (!on && f.contentWindow && f.contentWindow.PREVIEW) p3view = f.contentWindow.PREVIEW.view();
  S.preview = on; $("p3").hidden = !on; document.body.classList.toggle("preview", on); $("stage3").classList.toggle("on", on);
  const u = new URL(location.href); if (on) u.searchParams.set("view", "3d"); else u.searchParams.delete("view"); history.replaceState(null, "", u);
  if (on) loadPreview(); else { f.blur(); window.focus(); render(); } }  // the keys are the editor's again
async function loadPreview() {
  const f = document.querySelector("#p3 iframe"), w = $("p3w"); w.className = "on"; w.textContent = tx("p3.computing");
  for (;;) { let j; try { j = await api("/api/preview"); } catch (e) { w.className = "on err"; w.textContent = e.message; return showFail(e, "/api/preview"); }
    if (!S.preview) return;
    if (j.state === "computing") { await new Promise(r => setTimeout(r, 200)); continue; }
    if (j.state === "failed") { w.className = "on err"; w.textContent = tx("p3.failed") + "\n" + j.error; return; }
    p3Count(j.counts);
    if (j.key === p3key) { w.className = ""; f.contentWindow.focus(); return; }  // nothing changed: the same view
    w.textContent = tx("p3.drawing"); p3key = j.key; f.src = `/preview?key=${j.key.slice(0, 12)}`; return; } }
document.querySelector("#p3 iframe").addEventListener("load", e => {  // an answer that is not the page (the page says its own failures)
  const f = e.target; if (!f.getAttribute("src")) return; let text = "/preview";
  try { if (f.contentWindow.showFail) return; text = f.contentDocument.body.innerText; text = JSON.parse(text).error || text; } catch (err) { /* not a page of the editor, or no JSON */ }
  p3key = null; $("p3w").className = "on err"; $("p3w").textContent = tx("p3.failed") + "\n" + text; showFail(new Error(text), "/preview"); });
addEventListener("message", async e => { if (e.origin !== location.origin || !e.data || !e.data.bim2osm) return; const m = e.data;
  if (m.bim2osm === "ready") { $("p3w").className = ""; const p = document.querySelector("#p3 iframe").contentWindow.PREVIEW; if (p3view && p) p.restore(p3view); if (S.preview) document.querySelector("#p3 iframe").contentWindow.focus(); return; }
  if (m.bim2osm === "failed") { p3key = null; $("p3w").className = ""; return; }  // the frame says what; opening the tab tries again
  if (m.bim2osm !== "show") return;
  showPreview(false); if (S.stage !== m.stage) await loadStage(m.stage); if (S.stage !== m.stage) return;
  S.level = m.level; S.sel = (m.names || [m.name]).filter(n => cur().rooms.some(r => r.name === n)); S.mode = null; $("check").classList.remove("on"); drawTabs();
  if (m.show) ["above", "below"].forEach(sd => { S.show[sd] = m.show.includes(sd); });  // the cause is between two storeys: the lines of both
  S.place = m.mark ? {level: m.level, at: m.at} : null; syncToggles();
  const l = cur(), [px, py] = toPt(l, m.at), w = Math.max(10, 3 * m.size) / l.k, h = w * svg.clientHeight / svg.clientWidth;
  S.view[S.level] = [px - w / 2, py - h / 2, w, h]; render(); });
$("stage3").onclick = () => showPreview(true);
$("stage1").onclick = () => switchStage("outline"); $("stage2").onclick = () => switchStage("rooms");
$("close21").onclick = askClose; $("reopen21").onclick = askReopen; $("close22").onclick = askClose22;
