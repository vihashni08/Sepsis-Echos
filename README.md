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
.venv/bin/python -m sepsisward.api.app         # then open http://localhost:8000 and press Play
```

If you already have `models/` and `data/ward_pool.parquet` (they are in the release zip), skip the first two steps.
Tests: `.venv/bin/python -m pytest -q`.

Settings by environment variable: `BEDS` (default 8), `SECONDS_PER_HOUR` (default 3), `PORT` (default 8000).

## Layout

```
scripts/download_data.py      get PhysioNet 2019 and pack it into one table
scripts/train_model.py        5-fold evaluation vs NEWS2 and qSOFA, then the final model
sepsisward/data/features.py   label, hourly features (past only), NEWS2, qSOFA
sepsisward/model/model.py     XGBoost + calibration + alert statistics
sepsisward/model/explain.py   SHAP per measurement, what-if, plain sentences
sepsisward/agents/            bus, store, base agent, the six agents
sepsisward/ward/stream.py     ward clock, replay, bedside input
sepsisward/api/               FastAPI + WebSocket server, PDF report
web/                          the dashboard (plain HTML, CSS, JavaScript)
tests/                        pytest
```

## Limits (say these plainly)

- The data is hourly, so "real-time" means each reading is processed the moment it arrives, not second-by-second physiology.
- Treatments are not recorded in the data, so recommendations say "consider", never "give".
- In the replay the Coordinator's checks cannot change what happens to the patient; outcomes come from the data.
- Not validated on live patients.
