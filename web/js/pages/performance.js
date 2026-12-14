// Model performance: how the sepsis model compares with NEWS2 and qSOFA, on patients it never saw.
import { get, pct } from "../state.js";
import { bars, lineChart } from "../charts.js";

export const title = () => "Model performance";

export async function render(el) {
  el.innerHTML = `<p class="muted">Loading results…</p>`;
  const d = await get("/api/performance");
  if (!d || !d.model_results) { el.innerHTML = `<div class="card"><p>No results yet: run scripts/train_model.py and scripts/make_figures.py.</p></div>`; return; }
  const m = d.model_results, c = d.curves, sc = m.scores, w = m.early_warning;
  const model = sc["Model (vitals + labs)"], news = sc["NEWS2"], qs = sc["qSOFA"];
  const ward = Object.entries(w).find(([k]) => k.includes("ward setting"))[1], n5 = w["NEWS2 >= 5"];
  const ci = (x) => `${x[0].toFixed(3)}–${x[1].toFixed(3)}`;
  el.innerHTML = `
    <div class="card"><p><b>Task:</b> ${m.task}. <b>Data:</b> ${m.data.patients.toLocaleString()} ICU stays, ${m.data.rows.toLocaleString()} hourly rows,
      ${m.data.septic_patients.toLocaleString()} septic patients. <b>Method:</b> ${m.protocol}. ${m.data.held_out_ward_pool} more stays were held out for the live ward.</p></div>
    <div class="kpis">
      <div class="kpi"><div class="v">${model.roc_auc.toFixed(2)}</div><div class="l">Model ROC-AUC (NEWS2 ${news.roc_auc.toFixed(2)})</div></div>
      <div class="kpi"><div class="v">${model.pr_auc.toFixed(3)}</div><div class="l">Model PR-AUC (NEWS2 ${news.pr_auc.toFixed(3)})</div></div>
      <div class="kpi stable"><div class="v">${pct(ward.sensitivity, 0)}</div><div class="l">septic patients warned, ward setting (NEWS2≥5: ${pct(n5.sensitivity, 0)})</div></div>
      <div class="kpi stable"><div class="v">${ward.false_alerts_per_patient_day.toFixed(2)}</div><div class="l">false alerts / patient-day (NEWS2≥5: ${n5.false_alerts_per_patient_day.toFixed(2)})</div></div>
    </div>
    <div class="card"><h3>Scores with 95% confidence intervals</h3><table class="tbl"><tr><th>Method</th><th>ROC-AUC</th><th>95% CI</th><th>PR-AUC</th><th>95% CI</th></tr>
      ${[["Sepsis model (vitals + labs)", model], ["NEWS2", news], ["qSOFA", qs]].map(([n, s]) => `<tr><td>${n}</td><td>${s.roc_auc.toFixed(3)}</td><td class="muted">${ci(s.roc_auc_ci95)}</td><td>${s.pr_auc.toFixed(3)}</td><td class="muted">${ci(s.pr_auc_ci95)}</td></tr>`).join("")}</table>
      <p class="muted small">PR-AUC is low for every method because only ${pct(m.data.positive_hour_share)} of hours come within 6 hours of sepsis; chance level is ${m.data.positive_hour_share.toFixed(3)}.</p></div>
    <div class="row2">
      <div class="card"><h3>Alert trade-off: more warnings cost more false alarms</h3>${lineChart([
        { name: "Sepsis model", color: "#1f5fbf", dots: true, points: c.tradeoff_model.map((p) => [p.false_per_day, p.warned * 100]) },
        { name: "NEWS2 (thresholds 3 to 9)", color: "#e65100", dots: true, points: c.tradeoff_news2.map((p) => [p.false_per_day, p.warned * 100]) }],
        { xLabel: "false alerts per patient-day", yFormat: (t) => `${t}%`, yLabel: "septic patients warned", yMin: 0, xFormat: (t) => t.toFixed(1) })}
        <p class="muted small">The ward uses the model's alert line of ${pct(d.alert_line)}: ${ward.false_alerts_per_patient_day.toFixed(2)} false alerts per patient-day, chosen so staff are not swamped.</p></div>
      <div class="card"><h3>ROC curve</h3>${lineChart([{ name: `Model (${model.roc_auc.toFixed(2)})`, color: "#1f5fbf", points: c.roc_model },
        { name: `NEWS2 (${news.roc_auc.toFixed(2)})`, color: "#e65100", points: c.roc_news2 }, { name: "chance", color: "#999", dash: "4 4", width: 1, points: [[0, 0], [1, 1]] }],
        { xLabel: "false positive rate", yLabel: "true positive rate", yMin: 0, yMax: 1, xFormat: (t) => t.toFixed(1), yFormat: (t) => t.toFixed(1) })}</div>
    </div>
    <div class="row2">
      <div class="card"><h3>Calibration: is a 5% risk really 5%?</h3>${lineChart([{ name: "Model (deciles)", color: "#1f5fbf", dots: true, points: c.calibration.map((p) => [p.predicted * 100, p.observed * 100]) },
        { name: "perfect", color: "#999", dash: "4 4", width: 1, points: [[0, 0], [Math.max(...c.calibration.map((p) => p.predicted * 100)), Math.max(...c.calibration.map((p) => p.predicted * 100))]] }],
        { xLabel: "predicted risk (%)", yLabel: "observed (%)", yMin: 0, xFormat: (t) => t.toFixed(1), yFormat: (t) => t.toFixed(1) })}</div>
      <div class="card"><h3>What the model relies on overall (mean |SHAP|)</h3>${bars(c.importance.map((x) => ({ label: x.label, value: x.mean_abs_shap })), { format: (v) => v.toFixed(2) })}
        <p class="muted small">"Time in ICU" ranks first: in this dataset sepsis onset depends strongly on how long a patient has been in ICU. Say this in the viva; it is a known feature of PhysioNet 2019.</p></div>
    </div>
    <div class="card"><h3>Honest limits</h3><ul>
      <li>Many septic patients look unwell for a long time before diagnosis, so some warnings are less "early" than the 12-hour window suggests (median warning ${ward.median_warning_hours} h = the window's edge).</li>
      <li>Two US hospitals only; not validated on live patients.</li>
      <li>NEWS2 here lacks consciousness and supplemental oxygen (not recorded), so it is slightly weaker than at a real bedside.</li></ul></div>`;
}
