// Patient page: one bed in depth. Live vitals every second, sepsis risk over the stay, why (SHAP), what-if,
// labs, the bed's own timeline, a bedside entry form, and its decision reports.
import { S, VITALS, NAMES, NORMAL, UNITS, bedStatus, fmtV, get, pct, post, times } from "../state.js";
import { divergingBars, esc, lineChart, sparkline } from "../charts.js";

let vital = "HR";
export const title = (p) => p[0] ? `Patient · ${p[0]}` : "Patient";

export function render(el, params) {
  const bed = params[0];
  if (!bed) {
    el.innerHTML = `<div class="card"><h3>Choose a bed</h3><div class="pick">${S.beds.map((b) => `<a class="btn" href="#/patient/${encodeURIComponent(b)}">${b}</a>`).join("")}</div></div>`;
    return;
  }
  el.innerHTML = `
    <div class="card" id="p-head"></div>
    <div class="kpis" id="p-kpis"></div>
    <div class="card"><h3>Live vital signs <span class="muted small">(one reading a second from the bedside monitor; values between real hourly ICU readings are simulated)</span></h3><div class="vit-grid" id="p-live"></div></div>
    <div class="row2">
      <div class="card"><h3>Sepsis risk over this stay</h3><div id="p-risk"></div></div>
      <div class="card"><h3>Vital sign over this stay (hourly ICU readings)</h3>
        <div class="tabs" id="p-tabs">${VITALS.map((k) => `<button data-v="${k}" class="${k === vital ? "on" : ""}">${NAMES[k]}</button>`).join("")}</div>
        <div id="p-vital"></div></div>
    </div>
    <div class="row2">
      <div class="card"><h3>Why the model gives this risk (SHAP)</h3><div id="p-why"></div><div id="p-whatif"></div></div>
      <div class="card"><h3>Lab results</h3><div id="p-labs"></div></div>
    </div>
    <div class="row2">
      <div class="card"><h3>Timeline for this bed</h3><div id="p-events"></div></div>
      <div class="card"><h3>Bedside entry</h3>
        <p class="muted small">Type a reading as a nurse would. The Bed Monitor agent judges it within the same second.</p>
        <form id="p-form" class="form-grid">
          ${["HR", "O2Sat", "Resp", "SBP", "Temp"].map((k) => `<label>${NAMES[k]} <input name="${k}" type="number" step="${k === "Temp" ? 0.1 : 1}" placeholder="${UNITS[k]}"></label>`).join("")}
          <label>Lactate <input name="Lactate" type="number" step="0.1" placeholder="mmol/L"></label>
          <label>Consciousness (ACVPU) <select name="ACVPU"><option value="">not checked</option><option value="0">Alert</option>
            <option value="1">New confusion</option><option value="1">Responds to voice</option><option value="1">Responds to pain</option><option value="1">Unresponsive</option></select></label>
          <label>Oxygen <select name="Oxygen"><option value="">not checked</option><option value="0">Room air</option><option value="1">On oxygen</option></select></label>
          <button class="primary" type="submit">Send reading</button>
        </form>
        <h3 style="margin-top:18px">Decision reports</h3><div id="p-reports"></div>
        <button class="primary" id="p-gen">Generate decision report now</button>
      </div>
    </div>`;
  el.querySelector("#p-tabs").onclick = (e) => { if (e.target.dataset.v) { vital = e.target.dataset.v; el.querySelectorAll("#p-tabs button").forEach((b) => b.classList.toggle("on", b.dataset.v === vital)); update(el, params); } };
  el.querySelector("#p-form").onsubmit = (e) => {
    e.preventDefault();
    const values = {};
    new FormData(e.target).forEach((v, k) => { if (v !== "") values[k] = +v; });
    if (Object.keys(values).length) post("/api/bedside", { bed, values });
    e.target.reset();
  };
  el.querySelector("#p-gen").onclick = () => post(`/api/report/${encodeURIComponent(bed)}`);
  update(el, params);
}

export function update(el, params, ev) {
  const bed = params[0];
  const head = el.querySelector("#p-head");
  if (!bed || !head) return;
  const st = S.bed[bed];
  if (!st || !st.patient) { head.innerHTML = `<p class="muted">${bed}: waiting for the bedside monitor…</p>`; return; }
  const status = bedStatus(bed), line = st.alert_line ?? S.alertLine;
  head.innerHTML = `<div class="ph"><div><h2>${bed} · patient ${esc(st.patient)}</h2>
      <div class="muted">${Math.round(st.age)}-year-old ${st.sex} · ICU hour ${st.hour} · last nurse check: ${st.last_check_hour != null ? `ward hour ${st.last_check_hour}` : "none yet"}</div></div>
      <span class="status big ${status}">${status}</span></div>`;
  el.querySelector("#p-kpis").innerHTML = [
    ["Sepsis risk (next 6 h)", pct(st.risk), st.above_line ? "critical" : ""], ["Alert line", pct(line), ""],
    ["Times the line", times(st.risk, line), st.above_line ? "critical" : ""], ["NEWS2", st.news2?.total ?? "–", (st.news2?.total ?? 0) >= 5 ? "high" : ""],
    ["Own-trend CUSUM", (st.cusum ?? 0).toFixed(1), st.rising ? "watch" : ""],
    ["Reading → decision", st.latency_ms?.median != null ? `${st.latency_ms.median.toFixed(1)} ms` : "–", ""],
  ].map(([l, v, c]) => `<div class="kpi ${c}"><div class="v">${v}</div><div class="l">${l}</div></div>`).join("");

  const v = st.values || {}, live = st.live || [];
  el.querySelector("#p-live").innerHTML = VITALS.map((k) => {
    const abn = v[k] != null && (v[k] < NORMAL[k][0] || v[k] > NORMAL[k][1]);
    return `<div class="vit ${abn ? "abn" : ""}"><div class="muted small">${NAMES[k]}</div><div class="big">${fmtV(k, v[k])} <small>${UNITS[k]}</small></div>
      <div class="muted small">normal ${NORMAL[k][0]}–${NORMAL[k][1]} · NEWS2 ${st.news2?.parts?.[k] ?? "–"}</div>${sparkline(live.map((r) => r[k]), { color: abn ? "#c62828" : "#1f5fbf" })}</div>`;
  }).join("");

  el.querySelector("#p-risk").innerHTML = lineChart([{ name: "Sepsis risk", color: "#1f5fbf", points: (st.risk_series || []).map((r) => [r.hour, r.risk * 100]) }],
    { refLines: [{ y: line * 100, label: `alert line ${pct(line)}` }], yFormat: (t) => `${t}%`, xLabel: "ICU hour", yMin: 0, empty: "The risk line appears after the first few ICU hours." });
  el.querySelector("#p-vital").innerHTML = lineChart([{ name: NAMES[vital], color: "#1f5fbf", points: (st.hourly || []).map((r) => [r.hour, r[vital]]), dots: true }],
    { band: NORMAL[vital], xLabel: "ICU hour", yLabel: UNITS[vital], empty: "No readings yet." });

  const f = st.why?.factors || [];
  el.querySelector("#p-why").innerHTML = divergingBars(f.map((x) => ({ label: x.label, value: x.push })), { empty: "No single measurement stands out." }) +
    `<ul class="plain">${f.map((x) => `<li>${esc(x.text)}</li>`).join("")}</ul>`;
  el.querySelector("#p-whatif").innerHTML = (st.what_if || []).length ? `<h4>What would bring it under the line</h4>${st.what_if.slice(0, 3).map((w) => `<div class="whatif">${esc(w.text)}</div>`).join("")}`
    : st.above_line ? `<h4>What would bring it under the line</h4><p class="muted">No single vital sign moved back to normal would bring the risk under the line on its own.</p>` : "";

  const labs = st.labs || {};
  el.querySelector("#p-labs").innerHTML = Object.keys(labs).length ? `<table class="tbl"><tr><th>Test</th><th>Latest</th><th>Normal</th></tr>${Object.entries(labs).map(([k, x]) => `<tr><td>${NAMES[k] || k}</td><td>${typeof x === "number" ? x.toFixed(2).replace(/\.?0+$/, "") : x} <span class="muted">${UNITS[k] || ""}</span></td><td>${NORMAL[k] ? `${NORMAL[k][0]}–${NORMAL[k][1]}` : ""}</td></tr>`).join("")}</table>`
    : `<p class="muted">No lab results yet this stay.</p>`;
  el.querySelector("#p-events").innerHTML = (st.events || []).slice().reverse().map((e) => `<div class="ev"><span class="muted">ICU h ${e.icu_hour}</span> <b>${esc(e.kind)}</b> ${esc(e.text)}</div>`).join("") || `<p class="muted">Nothing yet.</p>`;
  const reps = S.reports.filter((r) => r.bed === bed).slice(0, 6);
  el.querySelector("#p-reports").innerHTML = reps.length ? reps.map((r) => `<a class="replink ${r.level}" href="#/report/${r.id}"><b>${r.id}</b> ICU h ${r.icu_hour} · <b>why written:</b> ${esc(r.trigger || "on request")}<div class="small">${esc(r.headline)}</div></a>`).join("") : `<p class="muted">No reports yet.</p>`;
}
