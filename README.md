# Sepsis-Echos: ICU Sepsis Early Warning with Cooperating Agents

**An intelligent healthcare monitoring and decision support system using multiple agents.**
Final-year project, B.Sc. Information Technology, SSN College of Engineering.
Team: Tia and Swetha Shri U.

Sepsis-Echos watches a simulated ICU ward in real time. Bedside monitors stream a reading every second for every bed.
A team of software agents scores each reading, predicts which patients are likely to develop **sepsis in the next
6 hours**, explains each prediction in clinical language, decides which beds the limited nurses should check first,
escalates any alert that nobody answers, and writes a structured SBAR decision report for the doctor.

It is **decision support only**. Every recommendation is phrased as "consider", and a clinician agrees with it or
overrides it.

> Sepsis is the body's extreme response to an infection, which starts to damage its own organs. It kills about
> 1 in 5 patients who develop it, and every hour of delay in treatment raises the risk of death. Catching it hours
> earlier is the goal of this system.

---

## What it does

- **Real-time monitoring.** A separate bedside monitor program streams 1 reading per second per bed over a WebSocket.
  Every reading is scored (NEWS2, qSOFA, SIRS) within milliseconds, and the dashboard shows the latency.
- **Agents that act on their own.** Six kinds of agent, each with its own goal, memory and decisions. They talk only
  through a message bus, and every message is logged and shown live.
- **Machine-learning risk.** An XGBoost model with calibrated probabilities predicts sepsis within 6 hours from vitals,
  lab results and their trends.
- **Explainable AI.** For every prediction: what raised the risk and what lowered it (TreeSHAP), each finding written
  in words with its normal range, its clinical meaning and how it compares with the patient's own baseline, which
  tests are missing, and a what-if ("which change would bring the risk below the alert line").
- **Clinical scores beside the model.** NEWS2 (Royal College of Physicians), qSOFA and partial SOFA (Sepsis-3), SIRS,
  and an organ dysfunction screen.
- **Decision reports.** Full SBAR (Situation, Background, Assessment, Recommendation) reports and shift handovers,
  viewable in the app and downloadable as PDF, with clinician sign-off.
- **Alert handling.** One alert per bed. It escalates nurse → doctor → rapid response team when not acknowledged,
  re-sounds if the patient gets worse, and closes itself after 2 ICU hours back under the thresholds.

## The agents

| Agent | Goal | Decides on its own |
|---|---|---|
| Bed Monitor (one per bed) | Never miss its patient getting worse | Red flags from the bedside scores, when to ask for a fresh risk check, how strongly to bid for a nurse, whether its own risk is trending up (CUSUM) |
| Risk and Explain | Give an accurate, explained sepsis risk | Calibrated risk, SHAP reasons, what-if counterfactual |
| Care Planner | Turn data into a decision a clinician can act on | SBAR report: findings, scores, missing tests, guideline-based actions |
| Nurse Coordinator | Use limited nurse time well and fairly | Contract-net auction each ward hour; learns which reasons for a check turn out right (Beta trust) |
| Alert and Escalation | Make sure every alert is seen | Who to notify, and when to escalate |
| Supervisor | Keep the team running | Restarts a crashed agent from its saved memory |

## Results

Trained and tested on the PhysioNet/CinC 2019 data (40,336 ICU stays from two hospitals), split by patient so that no
patient is in both training and testing.

| Check | Our model | NEWS2 | qSOFA |
|---|---|---|---|
| ROC-AUC, 5-fold cross-validation | **0.81** | 0.62 | 0.57 |
| PR-AUC, 5-fold cross-validation | **0.063** | 0.018 | |
| Train on hospital A, test on hospital B | **0.78** | 0.63 | |
| Train on hospital B, test on hospital A | **0.76** | 0.60 | |

Early warning, leaving out the 25% of septic patients who are already alarming on arrival:

| Rule | Warned before diagnosis | Warned 3 h or more before | Median warning | False alerts per patient-day |
|---|---|---|---|---|
| Our model (ward alert line) | **59%** | **51%** | **14.5 h** | **0.23** |
| NEWS2 ≥ 5 | 55% | 38% | 4 h | 1.22 |

So the model warns more patients, earlier, with about 5 times fewer false alarms. Full numbers are in `reports/` and on
the Model validation page.

---

## Set it up on your computer

You need **Python 3.11** (3.12 also works) and **Git**. Nothing else: no database server and no Node.js.
The trained model and the ward's patient data are included in this repository, so you can run the demo straight away
without downloading the full dataset or training anything.

### 1. Install Python and Git

- **macOS:** install [Homebrew](https://brew.sh), then `brew install python@3.11 git libomp`
  (`libomp` is needed by XGBoost on Mac).
- **Windows:** install Python 3.11 from [python.org](https://www.python.org/downloads/) (tick "Add python.exe to PATH"
  during setup) and [Git for Windows](https://git-scm.com/download/win).
- **Ubuntu/Debian Linux:** `sudo apt install python3.11 python3.11-venv git`

Check with `python3 --version` (Windows: `py -3.11 --version`).

### 2. Download the code

```bash
git clone https://github.com/vihashni08/Sepsis-Echos.git
cd Sepsis-Echos
```

### 3. Create a virtual environment and install the libraries

macOS and Linux:

```bash
python3.11 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Windows (PowerShell):

```powershell
py -3.11 -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

If PowerShell refuses to run the activate script, run
`Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` once and try again.

You will see `(.venv)` at the start of the prompt. Every command below assumes the environment is active.

### 4. Run it

```bash
python -m sepsisward.api.app
```

Open **http://localhost:8000** in a browser and press **Play** in the top bar. The bedside monitors start streaming,
and the agents begin working. Stop the server with `Ctrl + C`.

### 5. Run the tests (optional)

```bash
python -m pytest -q
```

All 11 tests should pass.

### Settings

Set these as environment variables before the run command (macOS/Linux: `BEDS=6 python -m sepsisward.api.app`;
Windows PowerShell: `$env:BEDS=6; python -m sepsisward.api.app`).

| Variable | Default | Meaning |
|---|---|---|
| `PORT` | 8000 | Port of the web server |
| `BEDS` | 8 | Number of beds on the ward |
| `DEVICES` | internal | `external` = do not start the bedside monitor program; run it yourself (below) |

To run the bedside monitors as their own program, for example on a second laptop on the same Wi-Fi:

```bash
DEVICES=external python -m sepsisward.api.app                                     # computer 1
python -m sepsisward.devices.bedside_monitor --server ws://<computer-1-ip>:8000/ws/device --beds 8   # computer 2
```

### Rebuild everything from the raw data (optional)

Only needed to retrain the model. It downloads about 40,000 files and training is CPU-heavy, so expect around an hour
in total.

```bash
python scripts/download_data.py      # PhysioNet 2019 data into data/ (about 15 minutes)
python scripts/train_model.py        # 5-fold evaluation and the final model into models/ and reports/
python scripts/make_figures.py       # ROC, PR, calibration and trade-off curves for the dashboard
python scripts/validate_more.py      # hospital A/B external validation and the early-warning table
```

`QUICK=1 python scripts/train_model.py` does a short check run with fewer trees.

### Troubleshooting

| Problem | Fix |
|---|---|
| `XGBoostError ... libomp` on Mac | `brew install libomp` |
| `Address already in use` | Another program uses port 8000: `PORT=8010 python -m sepsisward.api.app` |
| `ModuleNotFoundError: sepsisward` | Run commands from the project folder, with the virtual environment active |
| Page loads but nothing moves | Press Play in the top bar; check the terminal for errors |
| Old alerts or reports from a previous run | Stop the server and delete `data/ward.sqlite` |

---

## How the live data flows

```
bedside monitor program ──WebSocket, 1 reading/second/bed──▶ gateway ──▶ Bed Monitor agent ──▶ NEWS2, qSOFA, SIRS
     (separate process)                                                         │
                                                                                ├──▶ Risk and Explain agent (when a vital moves)
                                                                                ├──▶ Alert and Escalation agent
                                                                                └──▶ Nurse Coordinator (bids each ward hour)
                         all agent messages ──▶ message bus (logged to SQLite) ──▶ dashboard over WebSocket
```

Once per ICU hour the bedside monitor sends the real recorded row from the dataset. Every second in between, it sends
a reading on the line towards the next real value with a small random wobble. Those in-between readings are
**simulated**, and they are labelled as simulated everywhere. The model and every reported result use only the real
hourly data. In a hospital, the bedside monitor program would be replaced by an adapter that reads the monitors' HL7
feed.

## Pages

| Page | What it shows |
|---|---|
| Ward | Every bed: risk, NEWS2, qSOFA, SIRS, live vitals, status, open alerts; the last nurse auction |
| Patient | Tabs for one patient: overview, live vitals, explanation (XAI), labs, timeline with filters, reports; bedside entry |
| Alerts | Every alert with its reason, who was notified, escalation history, acknowledge and close |
| Reports | SBAR reports and shift handovers; each opens in full and downloads as PDF |
| Agents | Each agent's status, inbox, restarts and a kill button (to show the Supervisor at work); learned trust |
| Model validation | ROC, PR, calibration, alert trade-off against NEWS2, external validation, early-warning table |
| System design | The design and its limits, in plain words |

## Project layout

```
scripts/                      download data, train, make figures, external validation
sepsisward/data/features.py   sepsis label, hourly features (past data only), NEWS2, qSOFA
sepsisward/model/             XGBoost + calibration; SHAP explanations, what-if, findings in words
sepsisward/agents/            message bus, store, base agent and the six agents; clinical report wording
sepsisward/devices/           the bedside monitor program (a separate process)
sepsisward/ward/              ward patient pool, and the gateway that receives device messages
sepsisward/api/               FastAPI + WebSocket server, PDF reports
web/                          the dashboard (plain HTML, CSS and JavaScript, no build step)
models/                       the trained model (included)
data/ward_pool.parquet        300 held-out ICU stays the ward replays (included)
reports/                      evaluation results shown on the Model validation page
tests/                        pytest tests
```

Tech: Python 3.11, asyncio, FastAPI, WebSockets, SQLite, XGBoost, SHAP (TreeSHAP built into XGBoost), scikit-learn,
pandas, reportlab.

## Limits

- The dataset is hourly. The per-second readings between real hours are simulated.
- Treatments are not recorded in the dataset, so recommendations say "consider", never "give".
- In the replay, a nurse check cannot change what happens to the patient; outcomes come from the data.
- Partial SOFA only: some organ scores need data the dataset does not have (for example urine output and GCS).
- Tested on past data only. It has not been validated on live patients and is not a medical device.

## Data and licence

Data: [PhysioNet/Computing in Cardiology Challenge 2019](https://physionet.org/content/challenge-2019/1.0.0/),
Reyna M. et al., "Early Prediction of Sepsis From Clinical Data", Critical Care Medicine 48(2), 2020.
Open access under CC BY 4.0. The data is de-identified; `data/ward_pool.parquet` is a 300-stay subset of it.

Clinical rules: NEWS2 (Royal College of Physicians, 2017), Sepsis-3 qSOFA and SOFA (Singer et al., JAMA 2016),
SIRS (Bone et al., Chest 1992), Surviving Sepsis Campaign hour-1 bundle (2018).
