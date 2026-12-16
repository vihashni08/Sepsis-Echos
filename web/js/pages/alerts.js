// Alerts centre: every alert, its escalation history, and how fast it was raised and answered.
import { S, clockTime, post } from "../state.js";
import { esc } from "../charts.js";

let filter = "open";
export const title = () => "Alerts centre";

export function render(el) {
  el.innerHTML = `<div class="kpis" id="a-kpis"></div>
    <div class="card rules"><h3>What triggers an alert</h3>
      <table class="tbl"><tr><th>Alert</th><th>Rule</th><th>Goes first to</th><th>Source</th></tr>
        <tr><td><span class="tag bad">EMERGENCY</span></td><td>NEWS2 7 or more</td><td>Doctor on call</td><td>RCP NEWS2 chart 4</td></tr>
        <tr><td><span class="tag bad">URGENT</span></td><td>NEWS2 5 or 6</td><td>Bedside nurse</td><td>RCP NEWS2 chart 4</td></tr>
        <tr><td><span class="tag warn">SEPSIS RISK</span></td><td>AI sepsis risk (next 6 h) at or above ${S.alertLine != null ? (S.alertLine * 100).toFixed(1) : "2.9"}%,
          about 3× an average ICU hour; set for ~1 false alarm per patient every 4 days</td><td>Bedside nurse</td><td>This project's model</td></tr>
        <tr><td><span class="tag">no alert</span></td><td>One vital scores 3 on its own</td><td>Nurse check via the Coordinator</td><td>RCP NEWS2 chart 4</td></tr></table>
      <p class="muted small">One alert per bed: new triggers update it, and only a more serious one sounds it again. Unanswered alerts climb
        nurse → doctor → rapid response team every 30 s. An alert closes itself once the patient has been under every threshold for 2 ICU hours.</p></div>
    <div class="card"><div class="tabs" id="a-tabs">
      <button data-f="open" class="on">Open</button><button data-f="closed">Closed</button><button data-f="all">All</button><button data-f="EMERGENCY">Emergency</button>
      <button data-f="URGENT">Urgent</button><button data-f="SEPSIS RISK">Sepsis risk</button></div>
      <div id="a-list"></div></div>
`;
  el.querySelector("#a-tabs").onclick = (e) => {
    if (!e.target.dataset.f) return;
    filter = e.target.dataset.f;
    el.querySelectorAll("#a-tabs button").forEach((b) => b.classList.toggle("on", b.dataset.f === filter));
    update(el);
  };
  el.querySelector("#a-list").onclick = (e) => {
    const b = e.target.closest("button[data-act]");
    if (b) post(`/api/alerts/${b.dataset.id}/${b.dataset.act}`);
  };
  update(el);
}

const med = (xs) => { const s = xs.filter((x) => x != null).sort((a, b) => a - b); return s.length ? s[Math.floor(s.length / 2)] : null; };

const SEV = { EMERGENCY: 3, URGENT: 2, "SEPSIS RISK": 1 };

export function update(el) {
  const list = Object.values(S.alerts).sort((a, b) => b.id - a.id);
  const isOpen = (a) => a.status !== "RESOLVED";
  const open = list.filter(isOpen).sort((a, b) => (SEV[b.level] - SEV[a.level]) || (a.status === "ACKNOWLEDGED") - (b.status === "ACKNOWLEDGED") || b.id - a.id);
  const k = el.querySelector("#a-kpis");
  if (!k) return;
  const lat = med(list.map((a) => a.latency_ms)), resp = med(list.map((a) => a.response_s));
  const auto = list.filter((a) => a.closed_how === "patient improved").length;
  k.innerHTML = [["Open", open.length, open.length ? "high" : ""], ["Waiting for staff", open.filter((a) => a.status !== "ACKNOWLEDGED").length, ""],
    ["Closed: patient improved", auto, ""], ["Reading → alert (median)", lat != null ? `${lat.toFixed(1)} ms` : "–", ""],
    ["Staff response (median)", resp != null ? `${resp.toFixed(0)} s` : "–", ""]]
    .map(([l, v, c]) => `<div class="kpi ${c}"><div class="v">${v}</div><div class="l">${l}</div></div>`).join("");
  const shown = filter === "open" ? open : list.filter((a) => filter === "all" || (filter === "closed" ? !isOpen(a) : a.level === filter));
  el.querySelector("#a-list").innerHTML = shown.length ? `<table class="tbl alerts"><tr><th>Level</th><th>Bed</th><th>Why</th><th>Status</th><th>Raised</th><th></th></tr>
    ${shown.map((a) => {
      const reasons = Object.entries(a.reasons || { [a.level]: a.reason }).sort((x, y) => SEV[y[0]] - SEV[x[0]]);
      const last = a.history[a.history.length - 1];
      return `<tr class="lvl-${a.level.split(" ")[0]}">
      <td><span class="tag ${a.level === "SEPSIS RISK" ? "warn" : "bad"}">${a.level}</span><div class="muted small">#${a.id}</div></td>
      <td class="nowrap"><a href="#/patient/${encodeURIComponent(a.bed)}">${a.bed}</a></td>
      <td>${reasons.map(([lv, r]) => `<div>${reasons.length > 1 ? `<b>${lv}:</b> ` : ""}${esc(r.replace(/\.?\s*Fixed rule, alerting now[^.]*\./, ".").replace(/\s*\([\d.]+ ms after the reading left the monitor\)/, "").replace(/\.\.+/g, "."))}</div>`).join("")}
        ${a.repeats ? `<div class="muted small">triggered again ${a.repeats}× since</div>` : ""}</td>
      <td><b>${a.status}${a.closed_how ? ` (${esc(a.closed_how)})` : ""}</b><div class="muted small">${a.status === "RESOLVED" ? "" : `with ${a.notified}`}${a.response_s != null ? ` · answered in ${a.response_s.toFixed(0)} s` : ""}</div>
        <details class="small"><summary>${esc(last)}</summary>${a.history.map(esc).join("<br>")}</details></td>
      <td class="nowrap">${clockTime(a.created)}<div class="muted small">ward h ${a.ward_hour}${a.latency_ms != null ? ` · ${a.latency_ms.toFixed(0)} ms` : ""}</div></td>
      <td class="nowrap">${["NEW", "ESCALATED"].includes(a.status) ? `<button data-act="ack" data-id="${a.id}">Acknowledge</button> ` : ""}
          ${isOpen(a) ? `<button data-act="resolve" data-id="${a.id}">Resolve</button>` : ""}</td></tr>`;
    }).join("")}</table>`
    : `<p class="muted">${filter === "open" ? "No open alerts. The ward is calm." : "No alerts here."}</p>`;
}
