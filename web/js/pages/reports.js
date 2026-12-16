// Reports: the list of every decision report and shift handover, and the full structured view of one.
import { S, clockTime, get, pct, post } from "../state.js";
import { esc, divergingBars, lineChart } from "../charts.js";

export const title = (p) => (p[0] ? `Report ${p[0]}` : "Reports");

export function render(el, params, page) {
  if (page === "report" && params[0]) return renderOne(el, params[0]);
  el.innerHTML = `<div class="card"><div class="ph"><h3>Decision reports and shift handovers</h3>
      <div><button class="primary" id="r-hand">Generate shift handover</button></div></div>
      <p class="muted small">The Care Planner agent writes a decision report whenever a bed raises an alert, and whenever a doctor asks for one from a patient page.</p>
      <div id="r-list"></div></div>`;
  el.querySelector("#r-hand").onclick = () => post("/api/handover");
  update(el, params, null, page);
}

export function update(el, params, ev, page) {
  if (page === "report") {
    if (ev && ev.type === "hello" && params[0]) renderOne(el, params[0]);
    return;
  }
  const box = el.querySelector("#r-list");
  if (!box) return;
  box.innerHTML = S.reports.length ? `<table class="tbl"><tr><th>Report</th><th>Bed</th><th>ICU hour</th><th>Created</th><th>Status</th><th>Summary</th><th>Why written</th><th>Sign-off</th></tr>
    ${S.reports.map((r) => `<tr><td><a href="#/report/${r.id}"><b>${r.id}</b></a></td><td>${r.bed === "WARD" ? "Whole ward" : r.bed}</td><td>${r.icu_hour ?? "–"}</td>
      <td>${clockTime(r.created)}</td><td>${r.level ? `<span class="status ${r.level}">${r.level}</span>` : `<span class="tag">handover</span>`}</td>
      <td>${esc(r.headline)}</td><td class="small">${esc(r.trigger || "")}</td><td>${r.decision ? (r.decision.agree ? "accepted" : "overridden") : (r.kind === "patient" ? '<span class="muted">pending</span>' : "")}</td></tr>`).join("")}</table>`
    : `<p class="muted">No reports yet. They appear when a bed raises an alert.</p>`;
}

async function renderOne(el, id) {
  el.innerHTML = `<p class="muted">Loading ${id}…</p>`;
  const r = S.reportCache[id] && !id.startsWith("R") ? S.reportCache[id] : await get(`/api/reports/${id}`);
  if (!r) { el.innerHTML = `<div class="card"><p>Report ${esc(id)} not found.</p></div>`; return; }
  S.reportCache[id] = r;
  el.innerHTML = id.startsWith("H") ? handoverView(r) : patientView(r);
  const dec = el.querySelector("#r-decide");
  if (dec) dec.onsubmit = async (e) => {
    e.preventDefault();
    const f = new FormData(e.target);
    await post(`/api/reports/${id}/decision`, { agree: e.submitter.value === "accept", note: f.get("note") || "", clinician: f.get("who") || "Doctor on call" });
    delete S.reportCache[id];
    const row = S.reports.find((x) => x.id === id); if (row) row.decision = { agree: e.submitter.value === "accept" };
    renderOne(el, id);
  };
}

const chg = (x) => (x == null ? "–" : `${x > 0 ? "+" : ""}${(+x).toFixed(1)}`);

function patientView(r) {
  const h = r.header, s = r.situation, b = r.background, a = r.assessment, sm = r.summary;
  const recs = Object.entries(r.recommendations).filter(([, xs]) => xs.length).map(([g, xs]) => `
    <h4 class="rec-group ${g === "Immediate" ? "imm" : ""}">${g}</h4>
    <table class="tbl"><tr><th></th><th>Action</th><th>Why, for this patient</th><th>Source</th></tr>
    ${xs.map((x) => `<tr><td><input type="checkbox"></td><td><b>${esc(x.action)}</b></td><td>${esc(x.why)}</td><td class="small muted">${esc(x.source)}</td></tr>`).join("")}</table>`).join("");
  const dec = r.decision;
  return `<article class="report">
  <div class="card rep-head">
    <div class="ph"><div><div class="muted small">SEPSIS DECISION SUPPORT REPORT (SBAR)</div><h2>${h.report_id} · ${h.bed} · patient ${esc(h.patient)}</h2></div>
      <div><a class="btn" href="/api/reports/${h.report_id}/pdf">Download PDF</a> <a class="btn" href="#/patient/${encodeURIComponent(h.bed)}">Open patient</a></div></div>
    <table class="meta"><tr><td>Age / sex</td><td>${Math.round(h.age || 0)} / ${h.sex}</td><td>ICU hour</td><td>${h.icu_hour}</td><td>Generated</td><td>${new Date(h.generated_at * 1000).toLocaleString()}</td></tr>
      <tr><td>Triggered by</td><td>${esc(h.trigger)}</td><td>Author</td><td>${h.author}</td><td>Time in ICU</td><td>${b.hours_in_icu} h</td></tr></table>
  </div>
  <div class="card summary ${sm.level}"><div class="ph"><h3>Summary</h3><span class="status big ${sm.level}">${sm.level}</span></div>
    <p class="rep-headline"><b>${esc(sm.headline)}</b></p><ul class="rep-points">${sm.points.map((p) => `<li>${esc(p)}</li>`).join("")}</ul></div>

  <div class="card"><h3><span class="sbar">S</span> Situation</h3>
    ${s.text ? `<p class="narr">${esc(s.text)}</p>` : ""}
    <div class="kpis inline">${[["Sepsis risk (6 h)", pct(s.risk)], ["Alert line", pct(s.alert_line)], ["Times the line", s.times_line ? `${s.times_line.toFixed(1)}×` : "–"],
      ["NEWS2", s.news2], ["Response band", s.band.band], ["Red-zone vitals", s.red_flags.join(", ") || "none"]].map(([l, v]) => `<div class="kpi"><div class="v sm">${esc(v)}</div><div class="l">${l}</div></div>`).join("")}</div></div>

  <div class="card"><h3><span class="sbar">B</span> Background</h3>
    <p class="narr">${esc(b.text || "")}</p>
    <div class="row2"><div>${lineChart([{ name: "risk", color: "#1f5fbf", points: b.risk_series.map((p) => [p.hour, p.risk * 100]) }], { refLines: [{ y: s.alert_line * 100, label: "alert line" }], yFormat: (t) => `${t}%`, xLabel: "ICU hour", yMin: 0, height: 200, empty: "Risk trend appears after a few hours." })}</div>
      <div><table class="tbl"><tr><th>Vital sign</th><th>Now</th><th>6 h change</th><th>24 h change</th></tr>${b.vital_trends.map((v) => `<tr><td>${esc(v.name)} <span class="muted small">${v.unit}</span></td><td>${v.now}</td><td>${chg(v.change_6h)}</td><td>${chg(v.change_24h)}</td></tr>`).join("")}</table></div></div></div>

  <div class="card"><h3><span class="sbar">A</span> Assessment</h3>
    ${a.impression ? `<div class="impression"><div class="imp-label">Clinical impression: ${esc(sm.impression?.label || "")}</div><p>${esc(a.impression)}</p></div>` : ""}
    ${a.sirs ? `<div class="row2"><div><h4>SIRS criteria: ${a.sirs.count} of 4</h4><table class="tbl"><tr><th>Criterion</th><th>Value</th><th>Met</th></tr>
      ${a.sirs.rows.map((q) => `<tr><td>${esc(q.criterion)}</td><td>${esc(q.value)}</td><td>${q.met == null ? "–" : q.met ? "<b class='bad'>yes</b>" : "no"}</td></tr>`).join("")}</table>
      <p class="muted small">${esc(a.sirs.note)}</p></div>
      <div><h4>Organ dysfunction screen</h4>${a.organ_dysfunction.length ? `<ul>${a.organ_dysfunction.map((o) => `<li>${esc(o)}</li>`).join("")}</ul>` : `<p class="muted">No evidence on available results.</p>`}</div></div>` : ""}
    <div class="row2"><div><h4>NEWS2 (RCP 2017)</h4><table class="tbl"><tr><th>Parameter</th><th>Value</th><th>Points</th><th>Bands</th></tr>
      ${a.news2.map((n) => `<tr><td>${esc(n.parameter)}</td><td>${esc(n.value)}</td><td class="${n.points >= 3 ? "bad" : n.points >= 1 ? "warnc" : ""}">${n.points ?? "–"}</td><td class="small muted">${esc(n.bands)}</td></tr>`).join("")}
      <tr class="total"><td>Total</td><td></td><td>${s.news2}</td><td>${esc(s.band.band)}</td></tr></table></div>
    <div><h4>qSOFA: ${a.qsofa.total} of 3 <span class="muted">(mental state not recorded; 2+ is a warning)</span></h4><table class="tbl"><tr><th>Criterion</th><th>Value</th><th>Met</th></tr>
      ${a.qsofa.rows.map((q) => `<tr><td>${esc(q.criterion)}</td><td>${esc(q.value)}</td><td>${q.met == null ? "–" : q.met ? "<b class='bad'>yes</b>" : "no"}</td></tr>`).join("")}</table>
      <h4>SOFA by organ (partial): ${a.sofa.total}</h4><table class="tbl"><tr><th>Organ</th><th>Measure</th><th>Value</th><th>Points</th></tr>
      ${a.sofa.rows.map((o) => `<tr><td>${o.organ}</td><td>${o.measure}</td><td>${esc(o.value)}</td><td class="${o.points >= 2 ? "bad" : ""}">${o.points ?? "–"}</td></tr>`).join("")}</table>
      <p class="muted small">${esc(a.sofa.note)}</p></div></div>
    <h4>Measurements by organ system</h4>
    <div class="systems">${a.systems.map((sy) => `<div class="system ${sy.abnormal ? "abn" : ""}"><div class="sys-h"><b>${sy.system}</b><span>${esc(sy.verdict)}</span></div>
      <table class="tbl"><tr><th>Measurement</th><th>Value</th><th>Normal</th><th>Status</th><th>6 h</th><th>Measured</th></tr>
      ${sy.rows.map((m) => `<tr><td>${esc(m.name)}</td><td>${m.value} ${m.unit}</td><td class="muted">${m.normal}</td><td class="st-${m.status.replace(/ /g, "-")}">${m.status}</td><td>${chg(m.change_6h)}</td><td class="muted small">${m.measured ?? "–"}</td></tr>`).join("")}</table></div>`).join("")}</div>
    <div class="row2"><div><h4>Why the model gives this risk (SHAP)</h4>${divergingBars(a.why.map((f) => ({ label: f.label, value: f.push })))}
      <ul class="plain">${a.why.map((f) => `<li>${esc(f.text)}</li>`).join("")}</ul></div>
      <div><h4>What would bring it under the line</h4>${a.what_if.length ? a.what_if.map((w) => `<div class="whatif">${esc(w)}</div>`).join("") : `<p class="muted">Risk is under the alert line, or no single vital change would bring it under.</p>`}
      <h4>Missing or out-of-date tests</h4>${a.gaps.length ? `<ul>${a.gaps.map((g) => `<li>${esc(g.text)}</li>`).join("")}</ul>` : `<p class="muted">None.</p>`}</div></div></div>

  <div class="card"><h3><span class="sbar">R</span> Recommendation</h3>${recs}</div>

  <div class="row2"><div class="card"><h3>Timeline</h3>${r.timeline.length ? r.timeline.map((e) => `<div class="ev"><span class="muted">ICU h ${e.icu_hour}</span> <b>${esc(e.kind)}</b> ${esc(e.text)}</div>`).join("") : `<p class="muted">No events.</p>`}</div>
    <div class="card"><h3>Clinician sign-off</h3>${dec ? `<p><b>${dec.agree ? "Accepted" : "Overridden"}</b> by ${esc(dec.clinician || "clinician")}. ${esc(dec.note || "")}</p>
      <p class="muted small">The decision was sent to the Nurse Coordinator, which updates its trust in the grounds that led here.</p>` :
      `<form id="r-decide" class="form-grid one"><label>Clinician <input name="who" placeholder="Doctor on call"></label><label>Note or reason <input name="note" placeholder="Required when overriding"></label>
        <div><button class="primary" value="accept">Accept report</button> <button value="override">Override</button></div></form>`}</div></div>
  <p class="muted small">${esc(r.disclaimer)} Sources: ${r.sources.map(esc).join("; ")}.</p>
  </article>`;
}

function handoverView(r) {
  const c = r.counts;
  return `<article class="report"><div class="card rep-head"><div class="ph"><div><div class="muted small">SHIFT HANDOVER</div><h2>${r.handover_id} · ward hour ${r.icu_hour}</h2></div>
    <a class="btn" href="/api/reports/${r.handover_id}/pdf">Download PDF</a></div>
    <p>Generated ${new Date(r.generated_at * 1000).toLocaleString()} by the ${r.author}, which asked every Bed Monitor for its current state.</p>
    <div class="kpis inline">${[["Critical", c.critical, "critical"], ["High", c.high, "high"], ["Watch", c.watch, "watch"], ["Stable", c.stable, "stable"]].map(([l, v, k]) => `<div class="kpi ${k}"><div class="v">${v}</div><div class="l">${l}</div></div>`).join("")}</div></div>
    <div class="card"><table class="tbl"><tr><th>#</th><th>Bed</th><th>Patient</th><th>Status</th><th>Summary</th><th>Recent events</th><th>Pending</th></tr>
    ${r.beds.map((b, i) => `<tr><td>${i + 1}</td><td><a href="#/patient/${encodeURIComponent(b.bed)}">${b.bed}</a></td><td>${esc(b.patient || "–")}${b.age ? `<div class="muted small">${Math.round(b.age)} y ${b.sex}, ${b.hours_in_icu} h</div>` : ""}</td>
      <td><span class="status ${b.status}">${b.status}</span></td><td>${esc(b.summary)}</td><td class="small">${(b.last_events || []).map(esc).join("<br>") || "–"}</td><td>${(b.pending || []).map((p) => `<span class="tag">${esc(p)}</span>`).join(" ") || "–"}</td></tr>`).join("")}</table></div></article>`;
}
