// Agents console: each agent's goal and health, the Nurse Coordinator's auction and learning, and the live conversation.
import { S, post } from "../state.js";
import { bars, esc } from "../charts.js";

let who = "all";
export const title = () => "Agents console";

const ROLE = {
  bed: "Watches one bed: NEWS2 on every reading, asks for a risk when something changes, tracks its own trend, bids for nurse time.",
  risk_agent: "Calibrated XGBoost sepsis risk, SHAP reasons and what-if for any Bed Monitor that asks.",
  care_planner: "Writes the SBAR decision reports and the shift handover.",
  coordinator: "Runs a contract-net auction for nurse checks each ward hour; learns which grounds prove right.",
  alert_agent: "Sends alerts and climbs the escalation ladder when nobody answers.",
};

export function render(el) {
  el.innerHTML = `<div class="agent-grid" id="g-agents"></div>
    <div class="row2"><div class="card"><h3>Nurse Coordinator: trust in each ground (learned)</h3><div id="g-trust"></div>
      <p class="muted small">Trust = Beta(successes, failures) mean. It rises when checks given for that ground found real sepsis, or a doctor accepted the report.</p></div>
      <div class="card"><h3>Last auction</h3><div id="g-round"></div></div></div>
    <div class="card"><div class="ph"><h3>Live conversation between agents</h3><select id="g-who"><option value="all">All agents</option></select></div><div id="g-feed" class="feed"></div></div>
    <p class="muted small">Kill any agent to test robustness: the Supervisor restarts it from its saved memory, and messages sent while it was down wait in its inbox.</p>`;
  el.querySelector("#g-agents").onclick = (e) => { const b = e.target.closest("button[data-kill]"); if (b) post(`/api/agents/${encodeURIComponent(b.dataset.kill)}/kill`); };
  el.querySelector("#g-who").onchange = (e) => { who = e.target.value; update(el); };
  update(el);
}

export function update(el) {
  const g = el.querySelector("#g-agents");
  if (!g) return;
  g.innerHTML = S.agents.map((a) => {
    const bed = a.name.startsWith("monitor_");
    return `<div class="agent ${a.alive ? "" : "down"}"><div class="ph"><b>${bed ? `Bed Monitor · ${a.name.slice(8)}` : a.name.replace("_", " ")}</b>
      <span class="dot ${a.alive ? "" : "down"}"></span></div><div class="muted small">Goal: ${esc(a.goal)}</div>
      <div class="small">${esc(ROLE[bed ? "bed" : a.name] || "")}</div>
      <div class="small muted">inbox ${a.inbox} · restarts ${a.restarts}</div><button data-kill="${a.name}">Kill</button></div>`;
  }).join("");
  const sel = el.querySelector("#g-who");
  if (sel.options.length === 1) S.agents.forEach((a) => sel.add(new Option(a.name, a.name)));
  const t = S.coordinator?.trust || {};
  el.querySelector("#g-trust").innerHTML = Object.keys(t).length ? bars(Object.entries(t).map(([k, v]) => ({ label: k, value: v })), { format: (v) => v.toFixed(2) }) : "";
  const r = S.coordinator?.round;
  el.querySelector("#g-round").innerHTML = r ? `<p>Ward hour ${r.hour}. 2 nurse checks available; ${r.bids.length} bids.</p><table class="tbl"><tr><th>Bed</th><th>Ground</th><th>Bid</th><th>× trust → priority</th><th>Result</th></tr>
    ${r.bids.slice().sort((a, b) => b.priority - a.priority).map((b) => `<tr><td>${b.bed}</td><td>${esc(b.trigger)}</td><td>${b.value.toFixed(2)}</td><td>${b.priority.toFixed(2)}</td><td>${r.winners.includes(b.bed) ? '<span class="tag ok">awarded</span>' : '<span class="muted">not this round</span>'}</td></tr>`).join("")}</table>` : `<p class="muted">No auction yet.</p>`;
  const feed = el.querySelector("#g-feed"), atBottom = feed.scrollHeight - feed.scrollTop - feed.clientHeight < 60;
  feed.innerHTML = S.messages.filter((m) => m.reason && (who === "all" || m.sender === who || m.to === who)).slice(-250).map((m) =>
    `<div class="msg"><span class="muted small">h${m.ward_hour ?? ""} · ${new Date(m.time * 1000).toLocaleTimeString()}</span> <span class="who">${esc(m.sender)} → ${esc(m.to)}</span> <span class="kind">${esc(m.kind)}</span> ${esc(m.reason)}</div>`).join("");
  if (atBottom) feed.scrollTop = feed.scrollHeight;
}
