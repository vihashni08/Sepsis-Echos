// The app shell: a hash router (#/ward, #/patient/Bed 3, #/report/R0001 ...), the top bar, and live updates.
import { S, connect, post, subscribe } from "./state.js";
import * as ward from "./pages/ward.js";
import * as patient from "./pages/patient.js";
import * as alerts from "./pages/alerts.js";
import * as reports from "./pages/reports.js";
import * as agents from "./pages/agents.js";
import * as performance from "./pages/performance.js";
import * as about from "./pages/about.js";

const PAGES = { ward, patient, alerts, reports, report: reports, agents, performance, about };
const $ = (id) => document.getElementById(id);

// Visual style: ?style=monitor|ehr|hybrid in the address, or the Style menu; remembered in this browser.
const STYLES = ["hybrid", "ehr", "monitor", "classic"];
const fromUrl = new URLSearchParams(location.search).get("style");
document.body.dataset.theme = STYLES.includes(fromUrl) ? fromUrl : (localStorage.getItem("style") || "hybrid");
let current = null, params = [], lastUpdate = 0, pending = false;

function route() {
  const [name, ...rest] = (location.hash.replace(/^#\//, "") || "ward").split("/").map(decodeURIComponent);
  current = PAGES[name] ? name : "ward";
  params = rest;
  document.querySelectorAll("#nav a").forEach((a) => a.classList.toggle("active", a.dataset.page === (current === "report" ? "reports" : current)));
  const page = PAGES[current];
  $("title").textContent = page.title(params);
  page.render($("page"), params, current);
  window.scrollTo(0, 0);
}

function refresh(ev) {
  // redraw at most every 700 ms, so a busy second of readings does not make the page flicker
  const now = performance_now();
  if (ev && ["alert", "report", "handover", "hello"].includes(ev.type)) return run(ev);
  if (now - lastUpdate > 700) return run(ev);
  if (!pending) { pending = true; setTimeout(() => { pending = false; run(ev); }, 700); }
}
const performance_now = () => window.performance.now();
function run(ev) {
  lastUpdate = performance_now();
  topbar();
  const page = PAGES[current];
  if (page && page.update) page.update($("page"), params, ev, current);
}

function topbar() {
  const c = S.clock;
  $("clock").textContent = `Ward hour ${c.hour}`;
  $("unit").textContent = `Intensive Care Unit · ${S.beds.length || "–"} beds`;
  $("play").textContent = c.running ? "Pause" : "Play";
  $("play").classList.toggle("primary", !c.running);
  $("speed").value = String(Math.round(c.seconds_per_hour));
  const dev = $("devices");
  dev.className = `pill ${c.devices_online ? "ok" : "bad"}`;
  dev.textContent = c.devices_online ? `Monitors online · ${c.readings_per_second.toFixed(0)} readings/s` : (S.connected ? "Monitors offline" : "Server offline");
  const open = Object.values(S.alerts).filter((a) => ["NEW", "ESCALATED"].includes(a.status)).length;
  $("nav-alerts").textContent = open || "";
}

$("play").onclick = () => post("/api/control", { action: S.clock.running ? "pause" : "play" });
$("step").onclick = () => post("/api/control", { action: "step" });
$("speed").onchange = (e) => post("/api/control", { action: "speed", seconds_per_hour: +e.target.value });
window.addEventListener("hashchange", route);
subscribe(refresh);
connect();
route();

const pick = document.getElementById("style-pick");
pick.value = document.body.dataset.theme;
pick.onchange = () => { document.body.dataset.theme = pick.value; localStorage.setItem("style", pick.value); };
