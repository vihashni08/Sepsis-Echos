"""Tests for the parts that must never go wrong. Run:  .venv/bin/python -m pytest -q"""
from __future__ import annotations

import asyncio

import numpy as np
import pandas as pd

from sepsisward.agents import alert_agent as AA
from sepsisward.agents.bus import Bus, Message
from sepsisward.agents.care_planner import CarePlanner, news2_band, partial_sofa
from sepsisward.agents.coordinator import Coordinator
from sepsisward.agents.store import Store
from sepsisward.agents.supervisor import Supervisor
from sepsisward.data import features as F


def stay(hours: int, pid: str = "p1", seed: int = 0) -> pd.DataFrame:
    rng = np.random.RandomState(seed)
    d = pd.DataFrame({"patient_id": pid, "hour": range(hours), "Age": 70.0, "Gender": 1, "ICULOS": range(1, hours + 1)})
    for v, mu in {"HR": 85, "O2Sat": 97, "Temp": 37, "SBP": 120, "DBP": 70, "Resp": 16}.items():
        d[v] = mu + rng.randn(hours)
    for lab in F.LABS:
        d[lab] = np.nan
    d.loc[::2, "Temp"] = np.nan                                  # gaps, as in real data
    return d


# ---- data ------------------------------------------------------------------------------------------------------------
def test_features_never_use_the_future():
    long = stay(20)
    short = long.head(10)
    a, b = F.build(short), F.build(long).iloc[:10]
    pd.testing.assert_frame_equal(a.reset_index(drop=True), b.reset_index(drop=True))


def test_news2_bands_match_rcp_chart():
    one = pd.DataFrame([{"Resp": 25, "O2Sat": 91, "SBP": 90, "HR": 131, "Temp": 39.1}])
    parts = {k: int(v[0]) for k, v in F.news2_parts(one).items()}
    assert parts == {"Resp": 3, "O2Sat": 3, "SBP": 3, "HR": 3, "Temp": 2}
    normal = pd.DataFrame([{"Resp": 16, "O2Sat": 97, "SBP": 120, "HR": 70, "Temp": 37.0}])
    assert F.news2(normal)[0] == 0
    assert news2_band(7, False)["level"] == "high"
    assert news2_band(5, False)["level"] == "medium"
    assert news2_band(3, True)["level"] == "low-medium"


def test_partial_sofa():
    s = partial_sofa({"Platelets": 90, "Creatinine": 2.5, "Bilirubin_total": 0.8, "MAP": 60})
    assert s["parts"] == {"coagulation (platelets)": 2, "liver (bilirubin)": 0, "kidney (creatinine)": 2, "circulation (MAP)": 1}


# ---- agents ----------------------------------------------------------------------------------------------------------
def snapshot(**over) -> dict:
    hist = stay(12).replace({np.nan: None}).to_dict("records")
    b = {"bed": "Bed 1", "patient": "p1", "age": 70, "sex": "male", "history": hist, "risk": 0.02, "alert_line": 0.05,
         "why": {"factors": []}, "what_if": [], "news2": {"total": 1, "parts": {"HR": 0, "Resp": 0, "O2Sat": 1, "SBP": 0, "Temp": 0}},
         "latest": {"values": {"HR": 85.0, "Resp": 16.0, "O2Sat": 95.0, "SBP": 120.0, "Temp": 37.0},
                    "measured_hour": {"HR": 11, "Resp": 11, "O2Sat": 11, "SBP": 11, "Temp": 10}},
         "rising": False, "risk_logits": []}
    b.update(over)
    return b


def test_care_planner_only_suggests_bundle_when_sepsis_suspected():
    cp = CarePlanner("care_planner", Bus(Store()))
    calm = cp.build(snapshot())
    assert not calm["suspected_sepsis"]
    assert not any("blood cultures" in r["text"] for r in calm["recommendations"])
    assert any("Lactate has not been measured" in g for g in calm["assessment"]["gaps"])
    sick = cp.build(snapshot(risk=0.2))
    assert sick["suspected_sepsis"]
    assert any("blood cultures" in r["text"] for r in sick["recommendations"])
    assert all(r["source"] for r in sick["recommendations"])          # every recommendation cites its source


def test_coordinator_awards_the_strongest_bids_and_answers_the_rest():
    bus = Bus(Store())
    c = Coordinator("coordinator", bus, ["Bed 1", "Bed 2", "Bed 3"])
    c.memory["bids"] = {f"Bed {i}": {"bed": f"Bed {i}", "value": v, "trigger": "NEWS2", "hours_since_check": 1}
                        for i, v in [(1, 0.4), (2, 1.6), (3, 1.2)]}
    c.award(hour=5)
    awards = [bus.inbox(f"monitor_Bed {i}").get_nowait() for i in (2, 3)]
    assert [m.kind for m in awards] == ["award", "award"]
    assert bus.inbox("monitor_Bed 1").empty()                         # 0.4 is below alert level: no message needed


def test_coordinator_fairness_floor():
    bus = Bus(Store())
    c = Coordinator("coordinator", bus, ["Bed 1", "Bed 2", "Bed 3"])
    c.memory["bids"] = {"Bed 1": {"bed": "Bed 1", "value": 0.1, "trigger": "check overdue", "hours_since_check": 12},
                        "Bed 2": {"bed": "Bed 2", "value": 1.6, "trigger": "NEWS2", "hours_since_check": 1},
                        "Bed 3": {"bed": "Bed 3", "value": 1.2, "trigger": "NEWS2", "hours_since_check": 1}}
    c.award(hour=5)
    assert bus.inbox("monitor_Bed 1").get_nowait().kind == "award"     # long-unchecked bed gets one of the 2 checks
    assert bus.inbox("monitor_Bed 2").get_nowait().kind == "award"


def test_coordinator_learns_trust():
    c = Coordinator("coordinator", Bus(Store()), [])
    before = c.trust("rising trend")
    c.learn(["rising trend"], True, "test")
    assert c.trust("rising trend") > before


def test_alert_escalates_when_ignored(monkeypatch):
    monkeypatch.setattr(AA, "ESCALATE_AFTER_S", 0.05)

    async def run():
        bus = Bus(Store())
        a = AA.AlertAgent("alert_agent", bus)
        await a.handle(Message("monitor_Bed 1", "alert_agent", "risk_alert", {"bed": "Bed 1", "risk": 0.3, "alert_line": 0.1}))
        await asyncio.sleep(0.1)
        await a.on_idle()
        al = list(a.memory["open"].values())[0]
        assert al["status"] == "ESCALATED" and al["notified"] == "doctor on call"
        await a.handle(Message("dashboard", "alert_agent", "ack", {"alert_id": al["id"]}))
        assert al["status"] == "ACKNOWLEDGED"
    asyncio.run(run())


def test_supervisor_restarts_a_killed_agent_and_keeps_its_messages():
    async def run():
        bus = Bus(Store())
        sup = Supervisor(bus, {"alert_agent": lambda: AA.AlertAgent("alert_agent", bus)})
        sup.start_all()
        task = asyncio.create_task(sup.run())
        await asyncio.sleep(0.1)
        sup.kill("alert_agent")
        bus.send(Message("monitor_Bed 1", "alert_agent", "risk_alert", {"bed": "Bed 1", "risk": 0.3, "alert_line": 0.1}))
        await asyncio.sleep(1.6)
        assert sup.restarts["alert_agent"] == 1
        assert len(sup.agents["alert_agent"].memory["open"]) == 1   # the message sent while it was down was handled
        task.cancel()
        for t in sup.tasks.values():
            t.cancel()
    asyncio.run(run())
