// Patient page: one bed in depth. Live vitals every second, sepsis risk over the stay, why (SHAP), what-if,
// labs, the bed's own timeline, a bedside entry form, and its decision reports.
import { S, VITALS, NAMES, NORMAL, UNITS, bedStatus, fmtV, get, pct, post, times } from "../state.js";
import { divergingBars, esc, lineChart, sparkline } from "../charts.js";

let vital = "HR", section = "live";
const SECTIONS = [["live", "Live monitor"], ["trends", "Vital trends"], ["why", "Why this risk (XAI)"], ["labs", "Labs"],
  ["timeline", "Timeline"], ["entry", "Bedside entry & reports"]];
// timeline event kinds: [kind written by the Bed Monitor, label, colour]
const KINDS = [["NEWS2 alert", "NEWS2 alerts", "#c62828"], ["sepsis risk alert", "Sepsis risk alerts", "#e65100"],
  ["rising risk", "Rising risk", "#b26a00"], ["single red score", "Single red score", "#8d6e00"],
  ["nurse check", "Nurse checks", "#1f5fbf"], ["all clear", "All clear", "#2e7d32"], ["admitted", "Admission", "#555"]];
const COLOR = Object.fromEntries(KINDS.map(([k, , c]) => [k, c]));
let tlKinds = new Set(KINDS.map(([k]) => k).filter((k) => k !== "nurse check")), tlRange = "all", tlGroup = true;
export const title = (p) => p[0] ? `Patient · ${p[0]}` : "Patient";

export function render(root, params) {
  if (!params[0] && S.beds.length) { location.hash = `#/patient/${encodeURIComponent(S.beds[0])}`; return; }
  const bed = params[0];
  if (!bed) { root.innerHTML = `<p class="muted">Waiting for the ward…</p>`; return; }
  root.innerHTML = `<div class="pt-layout"><aside class="pt-list card"><h3>Patients</h3><div id="p-list"></div></aside><div class="pt-main" id="p-main"></div></div>`;
  const el = root.querySelector("#p-main");
  el.innerHTML = `
    <div class="card" id="p-head"></div>
    <div class="kpis" id="p-kpis"></div>
    <div class="ptabs" id="p-sections">${SECTIONS.map(([k, label]) => `<button data-s="${k}" class="${k === section ? "on" : ""}">${label}</button>`).join("")}</div>
    <section data-sec="live">
      <div class="card"><h3>Live vital signs <span class="muted small">(one reading a second from the bedside monitor; values between real hourly ICU readings are simulated)</span></h3><div class="vit-grid" id="p-live"></div></div>
      <div class="row2">
        <div class="card"><h3>Sepsis risk over this stay</h3><div id="p-risk"></div></div>
        <div class="card"><h3>At a glance</h3><div id="p-glance"></div></div>
      </div>
    </section>
    <section data-sec="trends">
      <div class="card"><h3>Vital sign over this stay (hourly ICU readings)</h3>
        <div class="tabs" id="p-tabs">${VITALS.map((k) => `<button data-v="${k}" class="${k === vital ? "on" : ""}">${NAMES[k]}</button>`).join("")}</div>
        <div id="p-vital"></div><p class="muted small">Green band: normal range. Each dot is a real hourly ICU reading.</p></div>
    </section>
    <section data-sec="why">
      <div id="p-xai"></div>
      <div class="row2">
        <div class="card"><h3>5. The same, as a chart (SHAP)</h3>
          <p class="muted small">Red bars pushed this patient's risk up, green bars pulled it down; a longer bar means a bigger effect.</p>
          <div id="p-why"></div></div>
        <div class="card"><h3>6. What would bring it under the alert line</h3><div id="p-whatif"></div>
          <h3 style="margin-top:18px">How to read this</h3><ul class="plain small">
            <li>Every patient starts from the <b>average ICU risk</b>. Each measurement then moves the risk up or down; the moves add up exactly to this patient's risk (SHAP, a standard XAI method).</li>
            <li><b>Strong / moderate / slight</b> is the size of the move.</li>
            <li>This explains <b>what the model used</b>. It does not prove that a value causes sepsis, and the model can be wrong: a clinician decides.</li></ul></div>
      </div>
    </section>
    <section data-sec="labs"><div class="card"><h3>Lab results</h3><div id="p-labs"></div></div></section>
    <section data-sec="timeline">
      <div class="card"><h3>Timeline for this bed</h3>
        <div class="tl-filters">
          <div class="chips" id="p-kinds">${KINDS.map(([k, label, color]) => `<label class="chip"><input type="checkbox" data-k="${k}" ${tlKinds.has(k) ? "checked" : ""}><i style="background:${color}"></i>${label}</label>`).join("")}</div>
          <div class="tl-opts">
            <label>Show <select id="p-range">${[["all", "whole stay"], ["6", "last 6 h"], ["12", "last 12 h"], ["24", "last 24 h"]].map(([v, l]) => `<option value="${v}" ${v === tlRange ? "selected" : ""}>${l}</option>`).join("")}</select></label>
            <label><input type="checkbox" id="p-group" ${tlGroup ? "checked" : ""}> group repeats</label>
          </div>
        </div>
        <div id="p-track"></div>
        <div id="p-events"></div></div>
    </section>
    <section data-sec="entry">
      <div class="row2">
      <div class="card"><h3>Bedside entry</h3>
        <p class="muted small">Type a reading as a nurse would. The Bed Monitor agent judges it within the same second.</p>
        <form id="p-form" class="form-grid">
          ${["HR", "O2Sat", "Resp", "SBP", "Temp"].map((k) => `<label>${NAMES[k]} <input name="${k}" type="number" step="${k === "Temp" ? 0.1 : 1}" placeholder="${UNITS[k]}"></label>`).join("")}
          <label>Lactate <input name="Lactate" type="number" step="0.1" placeholder="mmol/L"></label>
          <label>Consciousness (ACVPU) <select name="ACVPU"><option value="">not checked</option><option value="0">Alert</option>
            <option value="1">New confusion</option><option value="1">Responds to voice</option><option value="1">Responds to pain</option><option value="1">Unresponsive</option></select></label>
          <label>Oxygen <select name="Oxygen"><option value="">not checked</option><option value="0">Room air</option><option value="1">On oxygen</option></select></label>
          <button class="primary" type="submit">Send reading</button>
        </form></div>
      <div class="card"><h3>Decision reports</h3><div id="p-reports"></div>
        <button class="primary" id="p-gen">Generate decision report now</button></div>
      </div>
    </section>`;
  const showSection = () => {
    el.querySelectorAll("section[data-sec]").forEach((x) => { x.hidden = x.dataset.sec !== section; });
    el.querySelectorAll("#p-sections button").forEach((b) => b.classList.toggle("on", b.dataset.s === section));
  };
  el.querySelector("#p-sections").onclick = (e) => { const s = e.target.closest("button")?.dataset.s; if (s) { section = s; showSection(); update(el, params); } };
  showSection();
  el.querySelector("#p-glance").onclick = (e) => { const g = e.target.dataset.go; if (g) { e.preventDefault(); section = g; showSection(); update(el, params); } };
  el.querySelector("#p-kinds").onchange = (e) => { const k = e.target.dataset.k; if (k) { e.target.checked ? tlKinds.add(k) : tlKinds.delete(k); update(el, params); } };
  el.querySelector("#p-range").onchange = (e) => { tlRange = e.target.value; update(el, params); };
  el.querySelector("#p-group").onchange = (e) => { tlGroup = e.target.checked; update(el, params); };
  el.querySelector("#p-tabs").onclick = (e) => { if (e.target.dataset.v) { vital = e.target.dataset.v; el.querySelectorAll("#p-tabs button").forEach((b) => b.classList.toggle("on", b.dataset.v === vital)); update(el, params); } };
  el.querySelector("#p-form").onsubmit = (e) => {
    e.preventDefault();
    const values = {};
    new FormData(e.target).forEach((v, k) => { if (v !== "") values[k] = +v; });
    if (Object.keys(values).length) post("/api/bedside", { bed, values });
    e.target.reset();
  };
  el.querySelector("#p-gen").onclick = () => post(`/api/report/${encodeURIComponent(bed)}`);
  update(root, params);
}

export function update(root, params, ev) {
  const bed = params[0];
  if (!bed) { if (S.beds.length) location.hash = `#/patient/${encodeURIComponent(S.beds[0])}`; return; }
  const list = root.querySelector("#p-list");
  if (list) list.innerHTML = S.beds.map((b) => {
    const st = S.bed[b] || {};
    return `<a class="pl-row ${b === bed ? "on" : ""}" href="#/patient/${encodeURIComponent(b)}"><i class="dot ${bedStatus(b)}"></i>
      <span><b>${b}</b><small>${esc(st.patient || "–")} · ${st.age ? Math.round(st.age) : "–"}${st.sex ? st.sex[0].toUpperCase() : ""}</small></span>
      <span class="pl-num">${pct(st.risk)}<small>NEWS2 ${st.news2?.total ?? "–"} · qSOFA ${st.scores?.qsofa ?? "–"}</small></span></a>`;
  }).join("");
  const el = root.querySelector("#p-main") || root;
  const head = el.querySelector("#p-head");
  if (!bed || !head) return;
  const st = S.bed[bed];
  if (!st || !st.patient) { head.innerHTML = `<p class="muted">${bed}: waiting for the bedside monitor…</p>`; return; }
  const status = bedStatus(bed), line = st.alert_line ?? S.alertLine;
  head.innerHTML = `<div class="ph"><div><h2>${bed} · patient ${esc(st.patient)}</h2>
      <div class="muted">${Math.round(st.age)}-year-old ${st.sex} · ICU hour ${st.hour} · last nurse check: ${st.last_check_hour != null ? `ward hour ${st.last_check_hour}` : "none yet"}</div></div>
      <span class="status big ${status}">${status}</span></div>`;
  el.querySelector("#p-kpis").innerHTML = [
    ["Sepsis risk (next 6 h)", pct(st.risk), st.above_line ? "critical" : ""],
    [`× alert line (${pct(line)})`, times(st.risk, line), st.above_line ? "critical" : ""], ["NEWS2 (early warning)", st.news2?.total ?? "–", (st.news2?.total ?? 0) >= 5 ? "high" : ""],
    ["qSOFA (sepsis screen)", st.scores ? `${st.scores.qsofa}/${st.scores.qsofa_items}` : "–", (st.scores?.qsofa ?? 0) >= 2 ? "high" : ""],
    ["SIRS (inflammation)", st.scores ? `${st.scores.sirs}/${st.scores.sirs_items}` : "–", (st.scores?.sirs ?? 0) >= 2 ? "watch" : ""],
    ["Own-trend CUSUM", (st.cusum ?? 0).toFixed(1), st.rising ? "watch" : ""],
    ["Reading → decision", st.latency_ms?.median != null ? `${st.latency_ms.median.toFixed(1)} ms` : "–", ""],
  ].map(([l, v, c]) => `<div class="kpi ${c}"><div class="v">${v}</div><div class="l">${l}</div></div>`).join("");

  const v = st.values || {}, live = st.live || [];
  el.querySelector("#p-live").innerHTML = VITALS.map((k) => {
    const abn = v[k] != null && (v[k] < NORMAL[k][0] || v[k] > NORMAL[k][1]);
    return `<div class="vit ${abn ? "abn" : ""}" data-k="${k}"><div class="muted small">${NAMES[k]}</div><div class="big">${fmtV(k, v[k])} <small>${UNITS[k]}</small></div>
      <div class="muted small">normal ${NORMAL[k][0]}–${NORMAL[k][1]} · NEWS2 ${st.news2?.parts?.[k] ?? "–"}</div>${sparkline(live.map((r) => r[k]), { color: abn ? "#c62828" : "#1f5fbf" })}</div>`;
  }).join("");

  el.querySelector("#p-risk").innerHTML = lineChart([{ name: "Sepsis risk", color: "#1f5fbf", points: (st.risk_series || []).map((r) => [r.hour, r.risk * 100]) }],
    { refLines: [{ y: line * 100, label: `alert line ${pct(line)}` }], yFormat: (t) => `${t}%`, xLabel: "ICU hour", yMin: 0, empty: "The risk line appears after the first few ICU hours." });
  el.querySelector("#p-vital").innerHTML = lineChart([{ name: NAMES[vital], color: "#1f5fbf", points: (st.hourly || []).map((r) => [r.hour, r[vital]]), dots: true }],
    { band: NORMAL[vital], xLabel: "ICU hour", yLabel: UNITS[vital], empty: "No readings yet." });

  const f = st.why?.factors || [];
  el.querySelector("#p-why").innerHTML = divergingBars(f.map((x) => ({ label: x.label, value: x.push })), { empty: "No single measurement stands out." });
  el.querySelector("#p-xai").innerHTML = xai(st, f, line);
  el.querySelector("#p-whatif").innerHTML = (st.what_if || []).length ? st.what_if.slice(0, 3).map((w) => `<div class="whatif">${esc(w.text)}</div>`).join("") +
      `<p class="muted small">Each line changes one vital sign only, keeping everything else the same. It explains the model, not what a treatment would do.</p>`
    : st.above_line ? `<p class="muted">No single vital sign moved back to normal would bring the risk under the line on its own.</p>`
    : `<p class="muted">The risk is already under the alert line, so there is nothing to bring down.</p>`;

  const labs = st.labs || {};
  el.querySelector("#p-labs").innerHTML = Object.keys(labs).length ? `<table class="tbl"><tr><th>Test</th><th>Latest</th><th>Normal</th></tr>${Object.entries(labs).map(([k, x]) => `<tr><td>${NAMES[k] || k}</td><td>${k === "FiO2" ? `${Math.round(x * 100)}% oxygen` : typeof x === "number" ? x.toFixed(2).replace(/\.?0+$/, "") : x} <span class="muted">${UNITS[k] || ""}</span></td><td>${NORMAL[k] ? `${NORMAL[k][0]}–${NORMAL[k][1]}` : ""}</td></tr>`).join("")}</table>`
    : `<p class="muted">No lab results yet this stay.</p>`;
  timeline(el, st);
  const al = Object.values(S.alerts).find((a) => a.bed === bed && a.status !== "RESOLVED");
  const rep = S.reports.find((r) => r.bed === bed);
  el.querySelector("#p-glance").innerHTML = `<ul class="plain glance">
      <li><b>Alert:</b> ${al ? `<span class="tag ${al.level === "SEPSIS RISK" ? "warn" : "bad"}">${al.level}</span> ${al.status.toLowerCase()}, with ${al.notified} · <a href="#/alerts">open alerts</a>` : "none open"}</li>
      <li><b>Main reasons for the risk:</b><ul>${f.slice(0, 3).map((x) => `<li>${esc(x.text)}</li>`).join("") || "<li>none stand out</li>"}</ul>
        <a href="#" data-go="why">see the full explanation</a></li>
      <li><b>Trend:</b> ${st.rising ? "risk climbing against this patient's own past" : "no sustained rise"}</li>
      <li><b>Latest report:</b> ${rep ? `<a href="#/report/${rep.id}">${rep.id}</a> (ICU h ${rep.icu_hour}, ${esc(rep.trigger || "on request")})` : "none yet"}</li></ul>`;
  const reps = S.reports.filter((r) => r.bed === bed).slice(0, 6);
  el.querySelector("#p-reports").innerHTML = reps.length ? reps.map((r) => `<a class="replink ${r.level}" href="#/report/${r.id}"><b>${r.id}</b> ICU h ${r.icu_hour} · <b>why written:</b> ${esc(r.trigger || "on request")}<div class="small">${esc(r.headline)}</div></a>`).join("") : `<p class="muted">No reports yet.</p>`;
}


function timeline(el, st) {
  const all = st.events || [], now = st.hour ?? 0;
  const from = tlRange === "all" ? -Infinity : now - +tlRange;
  const ev = all.filter((e) => tlKinds.has(e.kind) && e.icu_hour >= from);
  // the track: one row per kind, a mark at each ICU hour something happened
  const lo = tlRange === "all" ? 0 : Math.max(0, now - +tlRange), hi = Math.max(now, lo + 1);
  const W = 900, L = 130, rowH = 22, kinds = KINDS.filter(([k]) => tlKinds.has(k));
  const x = (h) => L + ((h - lo) / (hi - lo)) * (W - L - 20), H = kinds.length * rowH + 30;
  let svg = `<svg class="chart" viewBox="0 0 ${W} ${H}" role="img" aria-label="timeline">`;
  kinds.forEach(([k, label, c], i) => {
    const y = 10 + i * rowH;
    svg += `<text class="lbl" x="${L - 8}" y="${y + 9}" text-anchor="end">${label}</text><line class="grid" x1="${L}" x2="${W - 20}" y1="${y + 5}" y2="${y + 5}"/>`;
    all.filter((e) => e.kind === k && e.icu_hour >= lo).forEach((e) => { svg += `<circle cx="${x(e.icu_hour)}" cy="${y + 5}" r="5" fill="${c}"><title>ICU h ${e.icu_hour}: ${esc(e.text)}</title></circle>`; });
  });
  const step = Math.max(1, Math.ceil((hi - lo) / 12));
  for (let h = Math.ceil(lo); h <= hi; h += step) svg += `<text class="tick" x="${x(h)}" y="${H - 4}" text-anchor="middle">${h}</text>`;
  el.querySelector("#p-track").innerHTML = kinds.length ? svg + `</svg><div class="muted small" style="text-align:center">ICU hour · hover a dot for details</div>` : "";
  // the list, newest first, optionally folding runs of the same kind into one line
  const rows = [];
  ev.slice().reverse().forEach((e) => {
    const last = rows[rows.length - 1];
    if (tlGroup && last && last.kind === e.kind && last.text === e.text) { last.n++; last.first = e.icu_hour; return; }
    rows.push({ ...e, n: 1, first: e.icu_hour });
  });
  el.querySelector("#p-events").innerHTML = rows.length ? `<div class="tl">${rows.map((r) => `<div class="tl-row"><i style="background:${COLOR[r.kind] || "#999"}"></i>
      <span class="tl-h">ICU h ${r.n > 1 ? `${r.first}–${r.icu_hour}` : r.icu_hour}</span><b>${esc(r.kind)}</b> ${esc(r.text)}${r.n > 1 ? ` <span class="muted">×${r.n}</span>` : ""}</div>`).join("")}</div>`
    : `<p class="muted">No events match these filters.</p>`;
}


const AVG_NOTE = "the average ICU patient";
const cap = (t) => t.charAt(0).toUpperCase() + t.slice(1);
function xai(st, f, line) {
  if (st.risk == null) return `<div class="card"><p class="muted">The explanation appears after the first risk check.</p></div>`;
  const avg = st.why?.average_risk, ratio = avg ? st.risk / avg : null;
  const measured = f.filter((x) => x.state !== "context" && x.state !== "missing");
  const up = measured.filter((x) => x.direction === "up"), down = measured.filter((x) => x.direction === "down");
  const missing = f.filter((x) => x.state === "missing"), context = f.filter((x) => x.state === "context");
  const names = (xs) => xs.slice(0, 3).map((x) => x.key === "FiO2" ? `extra oxygen (${Math.round(+x.value * 100)}%)`
    : `${x.label}${x.value != null ? ` (${x.value}${x.unit ? " " + x.unit : ""})` : ""}`).join(", ");
  const verdict = st.risk >= line ? `<b class="t-bad">above the alert line (${pct(line)})</b>, so the Alert agent has been told`
    : `below the alert line (${pct(line)})`;
  const summary = `This patient's chance of a sepsis diagnosis in the next 6 hours is <b>${pct(st.risk)}</b>${ratio ? `, about <b>${ratio >= 2 ? ratio.toFixed(0) : ratio.toFixed(1)}×</b> ${AVG_NOTE} (${pct(avg)})` : ""}. That is ${verdict}.
    ${up.length ? `The model is most concerned about <b>${names(up)}</b>.` : "No measured value is pushing the risk up."}
    ${down.length ? `Reassuring: <b>${names(down)}</b>.` : ""}
    ${missing.length ? `It also noticed that <b>${missing.map((x) => x.label).join(", ")}</b> ${missing.length > 1 ? "have" : "has"} not been measured yet.` : ""}`;
  const table = (xs, dir) => xs.length ? `<table class="tbl xai"><tr><th>Measurement</th><th>Body system</th><th>Now</th><th>Normal</th><th>Change</th><th>Effect</th><th>What it means</th></tr>
    ${xs.map((x) => `<tr><td><b>${esc(cap(x.label))}</b></td><td>${esc(x.system)}</td>
      <td class="${x.state === "high" || x.state === "low" ? "t-bad" : ""}">${x.value != null ? `${x.value} <span class="muted">${x.unit || ""}</span>` : "–"}${x.state === "high" || x.state === "low" ? ` <span class="small">(${x.state})</span>` : ""}</td>
      <td class="muted">${x.normal || "–"}</td>
      <td class="small">${[x.vs_usual && `${x.vs_usual} vs usual`, x.change_6h && `${x.change_6h} in 6 h`].filter(Boolean).join("<br>") || "–"}</td>
      <td><span class="eff ${dir} ${x.strength}">${x.strength} ${dir === "up" ? "▲" : "▼"}</span></td><td class="small">${esc(x.meaning || "")}</td></tr>`).join("")}</table>`
    : `<p class="muted">None.</p>`;
  return `<div class="card xai-sum"><h3>1. In plain words</h3><p>${summary}</p></div>
    <div class="card"><h3>2. What is raising the risk</h3>${table(up, "up")}</div>
    <div class="card"><h3>3. What is lowering the risk</h3>${table(down, "down")}</div>
    <div class="card"><h3>4. Missing tests and background</h3>
      ${missing.length ? `<table class="tbl xai"><tr><th>Not measured yet</th><th>Effect</th><th>Why it matters</th></tr>${missing.map((x) => `<tr><td><b>${esc(cap(x.label))}</b></td>
        <td><span class="eff ${x.direction} ${x.strength}">${x.strength} ${x.direction === "up" ? "▲" : "▼"}</span></td><td class="small">${esc(x.meaning)}</td></tr>`).join("")}</table>` : `<p class="muted">No missing test is affecting the risk.</p>`}
      ${context.length ? `<table class="tbl xai" style="margin-top:12px"><tr><th>Background factor</th><th>Value</th><th>Effect</th><th>Why it matters</th></tr>${context.map((x) => `<tr><td><b>${esc(cap(x.label))}</b></td><td>${x.value ?? "–"}</td>
        <td><span class="eff ${x.direction} ${x.strength}">${x.strength} ${x.direction === "up" ? "▲" : "▼"}</span></td><td class="small">${esc(x.meaning)}</td></tr>`).join("")}</table>` : ""}</div>`;
}
