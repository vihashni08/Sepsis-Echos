// Live dashboard. Everything on screen comes from events pushed by the server over one WebSocket.
// Buttons call the API, which turns each action into a message for the agents.

const S = { beds: [], bedState: {}, selected: null, alerts: {}, running: false, alertLine: null, reports: {} };
const $ = (id) => document.getElementById(id);
const NAMES = { HR: "Heart rate", O2Sat: "SpO2", Resp: "Resp. rate", SBP: "Systolic BP", Temp: "Temperature", DBP: "Diastolic BP" };
const UNITS = { HR: "bpm", O2Sat: "%", Resp: "/min", SBP: "mmHg", Temp: "°C", DBP: "mmHg" };
const NORMAL = { HR: [51, 90], O2Sat: [96, 100], Resp: [12, 20], SBP: [111, 219], Temp: [36.1, 38.0], DBP: [60, 90] };
const pct = (x) => (x == null ? "–" : `${(x * 100).toFixed(1)}%`);
const times = (r, line) => (r == null || !line ? "" : `${(r / line).toFixed(1)}× alert line`);
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const post = (url, body) => fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body || {}) });

// ---------------------------------------------------------------- connection
function connect() {
  const ws = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/ws`);
  ws.onmessage = (e) => handle(JSON.parse(e.data));
  ws.onclose = () => setTimeout(connect, 1000);
}

function handle(ev) {
  switch (ev.type) {
    case "hello":
      S.beds = ev.beds; S.alertLine = ev.state.alert_line;
      ev.state.alerts.forEach((a) => (S.alerts[a.id] = a));
      $("feed").innerHTML = ""; ev.state.messages.forEach(addMessage);
      setClock(ev.state); renderAgents(ev.state.agents); renderWard(); renderAlerts();
      if (ev.state.coordinator) renderCoordinator(ev.state.coordinator);
      if (!S.selected) select(S.beds[0]);
      break;
    case "clock": setClock(ev); break;
    case "bed":
      S.bedState[ev.bed] = ev.state; renderBed(ev.bed);
      if (ev.bed === S.selected) renderPatient();
      break;
    case "message": addMessage(ev.message); break;
    case "alert": S.alerts[ev.alert.id] = ev.alert; renderAlerts(); renderBed(ev.alert.bed); break;
    case "report": S.reports[ev.bed] = ev.report; if (ev.bed === S.selected) renderReport(); break;
    case "agents": renderAgents(ev.agents); break;
    case "coordinator": renderCoordinator(ev); break;
  }
}

// ---------------------------------------------------------------- header
function setClock(c) {
  $("clock").textContent = `Ward hour ${c.hour}`;
  S.running = c.running;
  $("play").textContent = c.running ? "Pause" : "Play";
  $("play").classList.toggle("primary", !c.running);
}
$("play").onclick = () => post("/api/control", { action: S.running ? "pause" : "play" });
$("step").onclick = () => post("/api/control", { action: "step" });
$("speed").onchange = (e) => post("/api/control", { action: "speed", seconds_per_hour: +e.target.value });

// ---------------------------------------------------------------- ward grid
function bedClass(bed) {
  const st = S.bedState[bed] || {};
  const open = Object.values(S.alerts).some((a) => a.bed === bed && a.status !== "RESOLVED");
  if (open || st.red_flag || st.above_line) return "alert";
  if (st.rising || (st.news2 && st.news2.total >= 5)) return "watch";
  return "";
}
function renderWard() {
  $("ward").innerHTML = S.beds.map((b) => `<div class="bed" id="tile-${b.replace(" ", "")}" onclick="select('${b}')"></div>`).join("");
  S.beds.forEach(renderBed);
}
function renderBed(bed) {
  const el = $(`tile-${bed.replace(" ", "")}`);
  if (!el) return;
  const st = S.bedState[bed] || {};
  el.className = `bed ${bedClass(bed)} ${bed === S.selected ? "selected" : ""}`;
  el.innerHTML = `<div class="name">${bed}${st.rising ? '<span class="tag warn">rising</span>' : ""}</div>
    <div class="risk">${pct(st.risk)}</div>
    <div class="meta">${times(st.risk, st.alert_line ?? S.alertLine)}</div>
    <div class="meta">NEWS2 ${st.news2 ? st.news2.total : "–"} · ICU hour ${st.hour ?? "–"}</div>`;
}
function select(bed) {
  S.selected = bed; S.beds.forEach(renderBed); renderPatient();
  fetch(`/api/report/${encodeURIComponent(bed)}`).then((r) => (r.ok ? r.json() : null)).then((rep) => {
    if (rep) S.reports[bed] = rep; else delete S.reports[bed];
    renderReport();
  });
}

// ---------------------------------------------------------------- patient panel
function spark(series, key, w = 140, h = 28) {
  const pts = series.map((r, i) => [i, r[key]]).filter((p) => p[1] != null);
  if (pts.length < 2) return "<svg></svg>";
  const ys = pts.map((p) => p[1]), lo = Math.min(...ys), hi = Math.max(...ys), n = series.length - 1 || 1;
  const d = pts.map(([i, y], k) => `${k ? "L" : "M"}${(i / n) * w},${h - 3 - ((y - lo) / (hi - lo || 1)) * (h - 6)}`).join("");
  return `<svg viewBox="0 0 ${w} ${h}" preserveAspectRatio="none"><path d="${d}" fill="none" stroke="#1f5fbf" stroke-width="1.5"/></svg>`;
}
function riskChart(series, line) {
  const w = 400, h = 90;
  if (series.length < 2) return `<p class="muted small">Risk history appears after a few hours.</p>`;
  const n = series.length - 1, y = (p) => h - 4 - Math.min(p / Math.max(line * 2, 0.05), 1) * (h - 8);
  const d = series.map((p, i) => `${i ? "L" : "M"}${(i / n) * w},${y(p)}`).join("");
  return `<svg viewBox="0 0 ${w} ${h}" preserveAspectRatio="none">
    <line x1="0" x2="${w}" y1="${y(line)}" y2="${y(line)}" stroke="#c62828" stroke-dasharray="4 4"/>
    <path d="${d}" fill="none" stroke="#1f5fbf" stroke-width="2"/></svg>`;
}
function renderPatient() {
  const bed = S.selected, st = S.bedState[bed];
  if (!st || !st.patient) { $("patient").innerHTML = `<p class="muted">${bed}: waiting for data.</p>`; return; }
  const v = st.values || {};
  const vit = ["HR", "O2Sat", "Resp", "SBP", "Temp", "DBP"].map((k) => {
    const abn = v[k] != null && (v[k] < NORMAL[k][0] || v[k] > NORMAL[k][1]);
    const val = v[k] == null ? "–" : k === "Temp" ? v[k].toFixed(1) : Math.round(v[k]);
    return `<div class="vital ${abn ? "abn" : ""}"><div class="muted small">${NAMES[k]}</div>
      <div class="v">${val} <span class="muted small">${UNITS[k]}</span></div>${spark(st.series, k)}</div>`;
  }).join("");
  const factors = (st.why?.factors || []);
  const maxPush = Math.max(0.01, ...factors.map((f) => Math.abs(f.push)));
  const why = factors.map((f) => `<div class="factor"><span>${esc(f.text)}</span>
      <div class="bar ${f.push > 0 ? "up" : "down"}" style="width:${(Math.abs(f.push) / maxPush) * 100}%"></div></div>`).join("");
  const whatIf = (st.what_if || []).slice(0, 2).map((w) => `<div class="whatif">${esc(w.text)}</div>`).join("");
  $("patient").innerHTML = `
    <div style="display:flex;justify-content:space-between;align-items:baseline">
      <h2 style="margin:0">${bed} · patient ${esc(st.patient)} · ${st.age ? Math.round(st.age) : "?"} y, ${st.sex || ""}</h2>
      <button class="primary" onclick="askReport()">Decision report</button></div>
    <p><strong style="font-size:22px">${pct(st.risk)}</strong> sepsis risk in the next 6 h
      <span class="muted">(alert line ${pct(st.alert_line ?? S.alertLine)}; ${times(st.risk, st.alert_line ?? S.alertLine)})</span>
      ${st.above_line ? '<span class="tag bad">above line</span>' : ""}${st.red_flag ? '<span class="tag bad">NEWS2 alert</span>' : ""}${st.single_red ? '<span class="tag warn">single red score</span>' : ""}
      ${st.rising ? '<span class="tag warn">rising vs own past</span>' : ""}
      · NEWS2 <strong>${st.news2?.total ?? "–"}</strong></p>
    <div class="riskchart">${riskChart(st.risk_series || [], st.alert_line ?? S.alertLine ?? 0.1)}</div>
    <div class="vitals">${vit}</div>
    <h2>Why this risk (SHAP)</h2>${why || '<p class="muted small">No strong factors yet.</p>'}
    ${whatIf ? `<h2>What would bring it under the line</h2>${whatIf}` : ""}`;
  const form = document.getElementById("bedside-tpl").content.cloneNode(true);
  $("patient").appendChild(form);
  $("patient").querySelector("form").onsubmit = (e) => {
    e.preventDefault();
    const values = {};
    new FormData(e.target).forEach((val, k) => { if (val !== "") values[k] = +val; });
    if (Object.keys(values).length) post("/api/bedside", { bed, values });
    e.target.reset();
  };
}
function askReport() { post(`/api/report/${encodeURIComponent(S.selected)}`); }

// ---------------------------------------------------------------- SBAR report
function renderReport() {
  const r = S.reports[S.selected], el = $("report");
  if (!r) { el.classList.add("hidden"); return; }
  el.classList.remove("hidden");
  const s = r.situation, b = r.background, a = r.assessment;
  const rows = a.measurements.map((m) => `<tr><td>${esc(m.name)}</td><td>${m.value} ${m.unit}</td><td>${m.normal}</td>
    <td class="${m.status}">${m.status}</td><td>${m.news2_points ?? ""}</td><td>${m.hours_ago} h ago</td></tr>`).join("");
  const recs = r.recommendations.map((x) => `<div class="rec"><span class="prio ${x.priority}">${x.priority}</span>${esc(x.text)}
    <span class="src">(${esc(x.source)})</span></div>`).join("");
  const sofa = Object.entries(a.sofa.parts).map(([k, v]) => `${k} ${v}`).join(", ") || "no labs yet";
  const dec = r.decision ? `<p><strong>Clinician decision:</strong> ${r.decision.agree ? "accepted" : "overridden"} ${esc(r.decision.note)}</p>` : `
    <p><button class="primary" onclick="decide(true)">Accept</button>
       <button onclick="decide(false)">Override…</button></p>`;
  el.innerHTML = `<div style="display:flex;justify-content:space-between;align-items:baseline">
      <h2 style="margin:0">SBAR decision report · ward hour ${r.ward_hour}</h2>
      <a href="/api/report/${encodeURIComponent(r.bed)}/pdf">Download PDF</a></div>
    <p><strong>${esc(r.headline)}</strong></p>
    <h3>S · Situation</h3><p class="small">Risk ${pct(s.risk)} (line ${pct(s.alert_line)}). NEWS2 ${s.news2}: ${esc(s.band.band)}.
      Red-zone vitals: ${s.red_flags.join(", ") || "none"}.</p>
    <h3>B · Background</h3><p class="small">${b.age ? Math.round(b.age) : "?"} y, ${b.sex}, ${b.hours_in_icu} h in ICU.
      Risk 6 h ago ${pct(b.risk_6h_ago)}${b.rising ? ", rising against own past" : ""}.</p>
    <h3>A · Assessment</h3>
    <table><tr><th>Measurement</th><th>Value</th><th>Normal</th><th>Status</th><th>NEWS2</th><th>Measured</th></tr>${rows}</table>
    <p class="small">qSOFA ${a.qsofa} ${a.qsofa_note}. Partial SOFA ${a.sofa.total} (${esc(sofa)}).</p>
    ${a.gaps.length ? `<p class="small"><strong>Missing tests:</strong> ${a.gaps.map(esc).join(" ")}</p>` : ""}
    <h3>R · Recommendation</h3>${recs}${dec}
    <p class="muted small">${esc(r.disclaimer)}</p>`;
}
function decide(agree) {
  const note = agree ? "" : prompt("Reason for overriding?") || "";
  post(`/api/report/${encodeURIComponent(S.selected)}/decision`, { agree, note }).then(() => select(S.selected));
}

// ---------------------------------------------------------------- alerts, feed, agents, coordinator
function renderAlerts() {
  const list = Object.values(S.alerts).filter((a) => a.status !== "RESOLVED").sort((a, b) => b.id - a.id);
  $("alerts").innerHTML = list.length ? list.map((a) => `<div class="alert ${a.level.split(" ")[0]} ${a.status}">
      <div class="row"><strong>${a.level} · ${a.bed}</strong><span class="tag ${a.status === "ESCALATED" ? "bad" : ""}">${a.status}</span></div>
      <div>${esc(a.reason)}</div><div class="muted">Notified: ${a.notified}</div>
      <div class="row" style="justify-content:flex-end">
        ${a.status !== "ACKNOWLEDGED" ? `<button onclick="post('/api/alerts/${a.id}/ack')">Acknowledge</button>` : ""}
        <button onclick="post('/api/alerts/${a.id}/resolve')">Resolve</button></div></div>`).join("")
    : `<p class="muted small">No open alerts.</p>`;
}
function addMessage(m) {
  if (!m.reason) return;
  const el = document.createElement("div");
  el.className = "msg";
  el.innerHTML = `<span class="hour">h${m.ward_hour ?? ""}</span><span class="who">${esc(m.sender)} → ${esc(m.to)}</span> ${esc(m.reason)}`;
  const feed = $("feed"), atBottom = feed.scrollHeight - feed.scrollTop - feed.clientHeight < 40;
  feed.appendChild(el);
  while (feed.children.length > 300) feed.removeChild(feed.firstChild);
  if (atBottom) feed.scrollTop = feed.scrollHeight;
}
function renderAgents(list) {
  const groups = {};
  list.forEach((a) => { const k = a.name.startsWith("monitor_") ? "Bed Monitors" : a.name; (groups[k] = groups[k] || []).push(a); });
  $("agents").innerHTML = `<table>${Object.entries(groups).map(([k, as]) => {
    const alive = as.every((a) => a.alive), restarts = as.reduce((s, a) => s + a.restarts, 0);
    const kill = as.length === 1 ? `<button onclick="post('/api/agents/${as[0].name}/kill')">Kill</button>` : "";
    return `<tr><td><span class="dot ${alive ? "" : "down"}"></span>${k}${as.length > 1 ? ` (${as.length})` : ""}</td>
      <td class="muted">${esc(as[0].goal)}</td><td>${restarts ? `restarted ${restarts}×` : ""}</td><td>${kill}</td></tr>`;
  }).join("")}</table>`;
}
function renderCoordinator(ev) {
  const trust = ev.trust ? Object.entries(ev.trust).map(([g, t]) => `<div class="trust"><span>${g}</span>
      <div class="track"><div class="fill" style="width:${t * 100}%"></div></div><span>${t.toFixed(2)}</span></div>`).join("") : "";
  const round = ev.round ? `<p>Hour ${ev.round.hour}: nurse checks went to <strong>${ev.round.winners.join(", ") || "nobody"}</strong>
      (${ev.round.bids.length} bids).</p>` : (S.lastRound || "");
  if (ev.round) S.lastRound = round;
  $("coord").innerHTML = `${round}<div class="muted">Trust in each kind of ground (learned from outcomes):</div>${trust}`;
}

connect();
