// Alerts centre: every alert, its escalation history, and how fast it was raised and answered.
import { S, clockTime, post } from "../state.js";
import { esc } from "../charts.js";

let filter = "open";
export const title = () => "Alerts centre";

export function render(el) {
  el.innerHTML = `<div class="kpis" id="a-kpis"></div>
    <div class="card"><div class="tabs" id="a-tabs">
      <button data-f="open" class="on">Open</button><button data-f="all">All</button><button data-f="EMERGENCY">Emergency</button>
      <button data-f="URGENT">Urgent</button><button data-f="SEPSIS RISK">Sepsis risk</button></div>
      <div id="a-list"></div></div>
    <p class="muted small">Escalation ladder: bedside nurse → doctor on call → rapid response team, one step every 30 seconds without acknowledgement.
      NEWS2 7 or more starts at the doctor (RCP emergency response).</p>`;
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

export function update(el) {
  const list = Object.values(S.alerts).sort((a, b) => b.id - a.id);
  const open = list.filter((a) => ["NEW", "ESCALATED"].includes(a.status));
  const k = el.querySelector("#a-kpis");
  if (!k) return;
  const lat = med(list.map((a) => a.latency_ms)), resp = med(list.map((a) => a.response_s));
  k.innerHTML = [["Open", open.length, open.length ? "high" : ""], ["Escalated now", list.filter((a) => a.status === "ESCALATED").length, ""],
    ["Total alerts", list.length, ""], ["Reading → alert (median)", lat != null ? `${lat.toFixed(1)} ms` : "–", ""],
    ["Staff response (median)", resp != null ? `${resp.toFixed(0)} s` : "–", ""]]
    .map(([l, v, c]) => `<div class="kpi ${c}"><div class="v">${v}</div><div class="l">${l}</div></div>`).join("");
  const shown = list.filter((a) => filter === "all" || (filter === "open" ? open.includes(a) : a.level === filter));
  el.querySelector("#a-list").innerHTML = shown.length ? `<table class="tbl alerts"><tr><th>#</th><th>Level</th><th>Bed</th><th>Raised</th><th>Reason</th><th>Status / notified</th><th>History</th><th></th></tr>
    ${shown.map((a) => `<tr class="lvl-${a.level.split(" ")[0]}"><td>${a.id}</td><td><span class="tag ${a.level === "SEPSIS RISK" ? "warn" : "bad"}">${a.level}</span></td>
      <td><a href="#/patient/${encodeURIComponent(a.bed)}">${a.bed}</a></td><td>${clockTime(a.created)}<div class="muted small">ward h ${a.ward_hour}${a.latency_ms != null ? ` · ${a.latency_ms.toFixed(0)} ms` : ""}</div></td>
      <td>${esc(a.reason)}</td><td><b>${a.status}</b><div class="muted small">${a.notified}${a.response_s != null ? ` · answered in ${a.response_s.toFixed(0)} s` : ""}</div></td>
      <td class="small">${a.history.map(esc).join("<br>")}</td>
      <td>${["NEW", "ESCALATED"].includes(a.status) ? `<button data-act="ack" data-id="${a.id}">Acknowledge</button>` : ""}
          ${a.status !== "RESOLVED" ? `<button data-act="resolve" data-id="${a.id}">Resolve</button>` : ""}</td></tr>`).join("")}</table>`
    : `<p class="muted">No alerts here.</p>`;
}
