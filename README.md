# Sepsis Ward Agents

**An intelligent healthcare monitoring and decision support system using multiple agents.**

A live ICU ward where six kinds of software agent watch every bed, predict who is likely to develop sepsis in the next
6 hours, explain why, decide which beds the limited nurses should check first, escalate alerts nobody answers, and
write a decision report (SBAR) for the doctor. It is decision support only: a clinician decides.

Built on ECHOS v2 (our earlier project), narrowed to sepsis in the ICU.

## The agents

| Agent | Goal | Decides on its own |
|---|---|---|
| Bed Monitor (one per bed) | Never miss its patient getting worse | Red flags (fixed NEWS2 rule), when a risk check is worth asking for, how hard to bid for a nurse, whether its own risk is trending up (CUSUM) |
| Risk and Explain | Give an accurate, explained sepsis risk | Risk (calibrated XGBoost), SHAP reasons, what-if counterfactual |
| Care Planner | Turn data into a decision a clinician can act on | SBAR report: scores, abnormal and missing tests, cited guideline actions |
| Nurse Coordinator | Use limited nurse time well and fairly | Contract-net auction each ward hour; learns which grounds for a check prove right |
| Alert and Escalation | Make sure every alert is seen | Who to notify; escalates nurse → doctor → rapid response team if not acknowledged |
| Supervisor | Keep the team running | Restarts a crashed agent from its saved memory |

## How the live data flows (real-time)

```
bedside monitor program  --WebSocket, 1 message/second/bed-->  gateway  -->  Bed Monitor agent  --> NEWS2 every reading
 (separate process)                                                                         \--> Risk agent when a vital moves
```

- `sepsisward/devices/bedside_monitor.py` is a separate program playing the bedside monitors. Once per ICU hour it sends
  the real recorded row from PhysioNet; every second in between it sends a reading on the line to the next real value
  with small random wobble. Those in-between readings are **simulated** and are labelled so everywhere.
- The Bed Monitor scores NEWS2 on every reading (median of the last 5, so one bad reading does not raise an alarm),
  asks for a fresh model risk when a vital moves by a meaningful amount, and records how long each reading took to
  reach a decision (shown on the dashboard, usually under 20 ms).
- Speed: in the top bar, 1 ICU hour = 60, 30, 15 or 6 seconds.

Agents only talk through the message bus (`sepsisward/agents/bus.py`); every message is saved to SQLite and shown live.

## Data

[PhysioNet/CinC Challenge 2019](https://physionet.org/content/challenge-2019/1.0.0/), about 40,000 ICU stays from two
hospitals, hourly vitals and labs, Sepsis-3 onset labels. Open access, CC BY 4.0. 300 stays are held out and never
used in training: the ward replays them.

## Run it (macOS or Linux, Python 3.11)

```bash
python3.11 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python scripts/download_data.py      # about 15 minutes, 40,336 files
.venv/bin/python scripts/train_model.py        # about 30 to 60 minutes; writes models/ and reports/model_results.json
.venv/bin/python scripts/make_figures.py       # charts for the Model performance page
.venv/bin/python -m sepsisward.api.app         # then open http://localhost:8000 and press Play
```

If you already have `models/` and `data/ward_pool.parquet` (they are in the release zip), skip the first two steps.
Tests: `.venv/bin/python -m pytest -q`.

Settings by environment variable: `BEDS` (default 8), `PORT` (default 8000), `DEVICES=external` (do not start the
bedside monitor program; run it yourself with `.venv/bin/python -m sepsisward.devices.bedside_monitor --server
ws://127.0.0.1:8000/ws/device --beds 8`, even from another laptop on the same network).

## Pages

| Page | What it shows |
|---|---|
| Ward overview | Every bed: risk, NEWS2, live vitals, status; the last nurse auction; agent messages |
| Patient | One bed: live vitals each second, risk over the stay, SHAP reasons, what-if, labs, timeline, bedside entry, its reports |
| Alerts centre | Every alert, who was notified, escalation history, reading-to-alert time, acknowledge or resolve |
| Reports | All SBAR reports and shift handovers; each opens as a full page and downloads as a PDF |
| Agents console | Each agent alive, its inbox, restarts, kill button; learned trust; the full auction |
| Model performance | ROC, PR, calibration, alert trade-off vs NEWS2, overall SHAP, honest limits |
| How it works | The design, in plain words, for the viva |

## The decision report (SBAR)

Written by the Care Planner automatically when a bed alerts (at most once per 4 ICU hours unless it gets worse), or on
request. Sections: status summary; Situation; Background (risk over the stay, vital trends over 6 and 24 h);
Assessment (NEWS2 table with bands, qSOFA, partial SOFA by organ, every measurement grouped by organ system with
normal range and status, SHAP reasons, what-if, missing tests); Recommendation (Immediate, Within 1 hour, Ongoing
monitoring, each with the patient-specific reason and its guideline source); timeline; clinician sign-off
(agree or override, which feeds back to the Nurse Coordinator's trust). The shift handover ranks every bed by need.

## Layout

```
scripts/download_data.py      get PhysioNet 2019 and pack it into one table
scripts/train_model.py        5-fold evaluation vs NEWS2 and qSOFA, then the final model
scripts/make_figures.py       ROC, PR, calibration and trade-off curves for the dashboard
sepsisward/data/features.py   label, hourly features (past only), NEWS2, qSOFA
sepsisward/model/model.py     XGBoost + calibration + alert statistics
sepsisward/model/explain.py   SHAP per measurement, what-if, plain sentences
sepsisward/agents/            bus, store, base agent, the six agents
sepsisward/devices/           the bedside monitor program (separate process)
sepsisward/ward/              patient pool and the gateway that receives device messages
sepsisward/api/               FastAPI + WebSocket server, PDF report
web/                          the dashboard (plain HTML, CSS, JavaScript)
tests/                        pytest
```

## Limits (say these plainly)

- The data is hourly. The per-second readings between real hours are simulated by the bedside monitor program;
  the model's training and all reported results use only the real hourly data.
- Treatments are not recorded in the data, so recommendations say "consider", never "give".
- In the replay the Coordinator's checks cannot change what happens to the patient; outcomes come from the data.
- Not validated on live patients.
