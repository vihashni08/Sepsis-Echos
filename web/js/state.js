// One shared store for the whole app, fed by the server's WebSocket. Pages subscribe and re-draw when it changes.

export const S = {
  beds: [], bed: {}, alerts: {}, messages: [], agents: [], reports: [], reportCache: {}, handover: null,
  clock: { hour: 0, running: false, seconds_per_hour: 30, devices_online: false, readings_per_second: 0 },
  coordinator: null, alertLine: null, connected: false,
};

const subs = new Set();
export const subscribe = (fn) => { subs.add(fn); return () => subs.delete(fn); };
const notify = (ev) => subs.forEach((fn) => fn(ev));

export const post = (url, body) => fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body || {}) }).then((r) => r.json());
export const get = (url) => fetch(url).then((r) => (r.ok ? r.json() : null));

function apply(ev) {
  switch (ev.type) {
    case "hello": {
      const st = ev.state;
      S.beds = ev.beds; S.alertLine = st.alert_line; S.coordinator = st.coordinator; S.agents = st.agents;
      S.alerts = {}; st.alerts.forEach((a) => (S.alerts[a.id] = a));
      S.messages = st.messages; S.reports = st.reports;
      Object.assign(S.clock, st);
      break;
    }
    case "clock": Object.assign(S.clock, ev); break;
    case "bed": S.bed[ev.bed] = ev.state; break;
    case "message": S.messages.push(ev.message); if (S.messages.length > 600) S.messages.splice(0, 100); break;
    case "alert": S.alerts[ev.alert.id] = ev.alert; break;
    case "agents": S.agents = ev.agents; break;
    case "coordinator": S.coordinator = { ...S.coordinator, ...ev }; break;
    case "report": {
      const r = ev.report;
      S.reportCache[r.header.report_id] = r;
      S.reports.unshift({ id: r.header.report_id, bed: r.bed, created: r.header.generated_at, kind: "patient", level: r.summary.level,
        headline: r.summary.headline, patient: r.header.patient, trigger: r.header.trigger, icu_hour: r.header.icu_hour, decision: null });
      break;
    }
    case "handover": {
      S.handover = ev.report; S.reportCache[ev.report.handover_id] = ev.report;
      const c = ev.report.counts;
      S.reports.unshift({ id: ev.report.handover_id, bed: "WARD", created: ev.report.generated_at, kind: "handover", level: null,
        headline: `Shift handover: ${c.critical} critical, ${c.high} high, ${c.watch} watch, ${c.stable} stable`, icu_hour: ev.report.icu_hour });
      break;
    }
  }
}

export function connect() {
  const ws = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/ws`);
  ws.onopen = () => { S.connected = true; };
  ws.onmessage = (e) => { const ev = JSON.parse(e.data); apply(ev); notify(ev); };
  ws.onclose = () => { S.connected = false; notify({ type: "disconnected" }); setTimeout(connect, 1000); };
}

// ---- helpers shared by pages
export const pct = (x, d = 1) => (x == null ? "–" : `${(x * 100).toFixed(d)}%`);
export const times = (r, line) => (r == null || !line ? "–" : `${(r / line).toFixed(1)}×`);
export const clockTime = (ts) => new Date(ts * 1000).toLocaleTimeString();
export const VITALS = ["HR", "O2Sat", "Resp", "SBP", "DBP", "Temp"];
export const NAMES = {"HR": "Heart rate", "O2Sat": "SpO2", "Resp": "Respiratory rate", "SBP": "Systolic BP", "DBP": "Diastolic BP", "Temp": "Temperature", "Lactate": "Lactate", "WBC": "White cell count", "Creatinine": "Creatinine", "Platelets": "Platelets", "Bilirubin_total": "Bilirubin", "BUN": "Urea (BUN)", "pH": "Blood pH", "HCO3": "Bicarbonate", "Glucose": "Glucose", "Hgb": "Haemoglobin", "FiO2": "Oxygen given (FiO2)", "MAP": "Mean arterial pressure"};
export const UNITS = {"HR": "bpm", "O2Sat": "%", "Temp": "°C", "SBP": "mmHg", "DBP": "mmHg", "Resp": "/min", "Lactate": "mmol/L", "WBC": "×10⁹/L", "Creatinine": "mg/dL", "Platelets": "×10⁹/L", "Bilirubin_total": "mg/dL", "BUN": "mg/dL", "pH": "", "HCO3": "mmol/L", "Glucose": "mg/dL", "Hgb": "g/dL", "FiO2": "", "MAP": "mmHg"};
export const NORMAL = {"HR": [51, 90], "O2Sat": [96, 100], "Temp": [36.1, 38.0], "SBP": [111, 219], "DBP": [60, 90], "Resp": [12, 20], "Lactate": [0.5, 2.0], "WBC": [4.0, 12.0], "Creatinine": [0.6, 1.2], "Platelets": [150, 400], "Bilirubin_total": [0.1, 1.2], "BUN": [7, 20], "pH": [7.35, 7.45], "HCO3": [22, 28], "Glucose": [70, 180], "Hgb": [12, 17], "MAP": [65, 110]};
export const fmtV = (k, v) => (v == null ? "–" : k === "Temp" ? v.toFixed(1) : Math.round(v));

export function bedStatus(bed) {
  // Status follows the patient's state now. An unanswered alert keeps a bed at least on "watch".
  const st = S.bed[bed] || {};
  const news = (st.news2 && st.news2.total) || 0;
  const open = Object.values(S.alerts).some((a) => a.bed === bed && ["NEW", "ESCALATED"].includes(a.status));
  if (news >= 7 || (st.above_line && news >= 5)) return "critical";
  if (st.above_line || news >= 5) return "high";
  if (st.rising || st.single_red || news >= 3 || open) return "watch";
  return "stable";
}
