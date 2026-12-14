// How it works: the architecture and what is real vs simulated, in plain words.
export const title = () => "How it works";

export function render(el) {
  el.innerHTML = `<div class="card prose">
  <h3>What this system does</h3>
  <p>Sepsis is the body's overreaction to an infection, which starts to damage its own organs. Every hour of delay in treating it costs lives,
  but its early signs look like many other things. This system watches every bed in an ICU ward, predicts which patients are likely to be
  diagnosed with sepsis in the next 6 hours, explains why, decides who the limited nurses should check first, makes sure every alert is seen,
  and writes a structured decision report for the doctor. It supports clinicians; it never decides for them.</p>

  <h3>The pipeline, from bedside to decision</h3>
  <ol>
    <li><b>Bedside monitors</b> (a separate program) stream each bed's vital signs to the server every second over a WebSocket, like real monitors on a hospital network.</li>
    <li>The <b>device gateway</b> turns each reading into a message for that bed's <b>Bed Monitor agent</b>.</li>
    <li>The Bed Monitor scores <b>NEWS2</b> on every reading (median of the last 5 seconds). NEWS2 7+ or 5–6 goes to the <b>Alert agent</b> at once, by fixed rule.</li>
    <li>Every ICU hour, and whenever the vitals change meaningfully, the Bed Monitor asks the <b>Risk and Explain agent</b> for a sepsis risk. It answers with the
      probability, the reasons (<b>SHAP</b>) and, above the line, a <b>what-if</b>.</li>
    <li>If the risk crosses the alert line, the Bed Monitor alerts and asks the <b>Care Planner agent</b> for an SBAR decision report.</li>
    <li>Every ward hour the <b>Nurse Coordinator</b> runs an auction: each bed bids its most urgent ground; two nurse checks go to the highest priority,
      with a fairness rule for beds not seen for 8 hours. It learns from outcomes and doctors' decisions which grounds to trust.</li>
    <li>The <b>Alert agent</b> escalates any alert nobody acknowledges: nurse → doctor → rapid response team.</li>
    <li>The <b>Supervisor</b> restarts any agent that crashes; it resumes from its saved memory and no message is lost.</li>
  </ol>

  <h3>Why these are agents, not just functions</h3>
  <ul><li>Each has its own goal, its own memory (saved in SQLite) and its own inbox, and runs in its own loop.</li>
    <li>They only interact by messages on the bus; nothing calls another agent's code directly.</li>
    <li>They decide for themselves: when to ask for a risk, how hard to bid, who wins the auction, when to escalate.</li>
    <li>They compete for a scarce resource (nurse time) and negotiate it, and the Coordinator learns from feedback.</li></ul>

  <h3>What is real and what is simulated</h3>
  <ul><li><b>Real:</b> every patient is a real ICU stay from PhysioNet/CinC 2019 that the model never trained on, with its real hourly vitals and lab results, and its real outcome.</li>
    <li><b>Simulated:</b> the vitals between two real hourly readings (a line between them plus realistic second-to-second wobble), the nurses, and the doctors' responses.</li>
    <li><b>Live:</b> readings typed in the bedside form on a patient page go straight into the same pipeline.</li></ul>

  <h3>Guidelines used</h3>
  <ul><li>Royal College of Physicians, NEWS2 (2017), chart 4: clinical response to trigger thresholds.</li>
    <li>Surviving Sepsis Campaign hour-1 bundle (Levy, Evans and Rhodes, 2018).</li>
    <li>Sepsis-3 definitions, SOFA and qSOFA (Singer et al., 2016).</li></ul>
  </div>`;
}
