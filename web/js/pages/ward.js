// Ward overview: every bed at a glance, live, most urgent first in colour.
import { S, bedStatus, fmtV, pct, times } from "../state.js";
import { esc, sparkline } from "../charts.js";

export const title = () => "Ward overview";

export function render(el) {
  el.innerHTML = `
    <div class="kpis" id="w-kpis"></div>
    <div class="grid-beds" id="w-beds"></div>
    <div class="row2">
      <div class="card"><h3>Nurse Coordinator: last round</h3><div id="w-round"></div></div>
      <div class="card"><h3>Latest from the agents</h3><div id="w-feed" class="feed short"></div></div>
    </div>`;
  update(el);
}

export function update(el) {
  const counts = { critical: 0, high: 0, watch: 0, stable: 0 };
  S.beds.forEach((b) => counts[bedStatus(b)]++);
  const open = Object.values(S.alerts).filter((a) => ["NEW", "ESCALATED"].includes(a.status));
  const lat = S.beds.map((b) => S.bed[b]?.latency_ms?.median).filter((x) => x != null).sort((a, b) => a - b);
  const k = el.querySelector("#w-kpis");
  if (!k) return;
  k.innerHTML = [
    ["Critical", counts.critical, "critical"], ["High", counts.high, "high"], ["Watch", counts.watch, "watch"], ["Stable", counts.stable, "stable"],
    ["Open alerts", open.length, open.length ? "high" : ""], ["Reading → decision", lat.length ? `${lat[Math.floor(lat.length / 2)].toFixed(1)} ms` : "–", ""],
  ].map(([l, v, c]) => `<div class="kpi ${c}"><div class="v">${v}</div><div class="l">${l}</div></div>`).join("");

  el.querySelector("#w-beds").innerHTML = S.beds.map((bed) => {
    const st = S.bed[bed] || {}, status = bedStatus(bed), v = st.values || {};
    const tags = [st.above_line && `<span class="tag bad">risk above line</span>`, st.red_flag && `<span class="tag bad">NEWS2 alert</span>`,
      st.single_red && `<span class="tag warn">single red score</span>`, st.rising && `<span class="tag warn">rising</span>`,
      Object.values(S.alerts).some((a) => a.bed === bed && ["NEW", "ESCALATED"].includes(a.status)) && `<span class="tag bad">alert not answered</span>`].filter(Boolean).join("");
    const vit = ["HR", "O2Sat", "Resp", "SBP", "Temp"].map((x) => `<div data-k="${x}"><span>${x === "O2Sat" ? "SpO2" : x === "Resp" ? "RR" : x}</span><b>${fmtV(x, v[x])}</b></div>`).join("");
    return `<a class="bedcard ${status}" href="#/patient/${encodeURIComponent(bed)}">
      <div class="bc-head"><strong>${bed}</strong><span class="status ${status}">${status}</span></div>
      <div class="bc-who">${st.patient ? `${esc(st.patient)} · ${Math.round(st.age || 0)} y ${st.sex || ""} · ICU h ${st.hour ?? "–"}` : "Waiting for monitor…"}</div>
      <div class="bc-risk"><b>${pct(st.risk)}</b><span>sepsis risk · ${times(st.risk, st.alert_line ?? S.alertLine)} line</span></div>
      <div class="bc-news scores"><span title="National Early Warning Score 2 (0-20): general deterioration">NEWS2 <b>${st.news2?.total ?? "–"}</b></span>
        <span title="quick SOFA (Sepsis-3 bedside screen): 2 or more is a warning">qSOFA <b class="${(st.scores?.qsofa ?? 0) >= 2 ? "t-bad" : ""}">${st.scores?.qsofa ?? "–"}</b></span>
        <span title="SIRS criteria: systemic inflammation">SIRS <b>${st.scores?.sirs ?? "–"}</b></span></div>
      <div class="bc-vitals">${vit}</div>
      ${sparkline((st.live || []).map((r) => r.HR), { color: "#c62828" })}
      <div class="bc-tags">${tags}</div></a>`;
  }).join("");

  const r = S.coordinator?.round;
  el.querySelector("#w-round").innerHTML = r ? `<p>Ward hour ${r.hour}: nurse checks went to <b>${r.winners.join(", ") || "nobody"}</b> from ${r.bids.length} bids.</p>
    <table class="tbl"><tr><th>Bed</th><th>Ground</th><th>Bid</th><th>Priority</th><th></th></tr>${r.bids.slice().sort((a, b) => b.priority - a.priority).map((b) =>
      `<tr><td>${b.bed}</td><td>${esc(b.trigger)}</td><td>${b.value.toFixed(2)}</td><td>${b.priority.toFixed(2)}</td><td>${r.winners.includes(b.bed) ? '<span class="tag ok">nurse check</span>' : ""}</td></tr>`).join("")}</table>`
    : `<p class="muted">The first auction runs at the next ward hour.</p>`;
  el.querySelector("#w-feed").innerHTML = S.messages.filter((m) => m.reason).slice(-8).reverse().map((m) =>
    `<div class="msg"><span class="who">${esc(m.sender)} → ${esc(m.to)}</span> ${esc(m.reason)}</div>`).join("");
}
