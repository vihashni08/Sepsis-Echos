"""Alert and Escalation agent. Goal: make sure every alert is seen by someone who can act.

Alerts come from Bed Monitors (red_flag, risk_alert); nurse tasks come from the Nurse Coordinator.
Each alert goes to the bedside nurse first. If nobody acknowledges it in time it climbs the ladder on its own:
    nurse -> doctor -> rapid response team (RRT)
It checks its timers every second, even when no message arrives (on_idle), so an ignored alert cannot be forgotten.
Status: NEW -> ACKNOWLEDGED -> RESOLVED, or ESCALATED along the way.
"""
from __future__ import annotations

import time

from sepsisward.agents.base import Agent
from sepsisward.agents.bus import Message

LADDER = ["bedside nurse", "doctor on call", "rapid response team"]
ESCALATE_AFTER_S = 30          # real seconds before climbing one step (short so it shows in a demo)


class AlertAgent(Agent):
    goal = "Make sure every alert is seen"

    def initial_memory(self) -> dict:
        return {"next_id": 1, "open": {}, "tasks": []}

    def new_alert(self, bed: str, level: str, reason: str, data: dict, start_step: int = 0) -> None:
        m = self.memory
        # one open alert per bed and level: a repeat updates it instead of flooding the staff
        for a in m["open"].values():
            if a["bed"] == bed and a["level"] == level and a["status"] in ("NEW", "ESCALATED"):
                a["reason"], a["data"] = reason, data
                self.save(a)
                return
        a = {"id": m["next_id"], "bed": bed, "level": level, "reason": reason, "data": data, "status": "NEW",
             "step": start_step, "notified": LADDER[start_step], "since": time.time(), "created": time.time(),
             "ward_hour": self.bus.clock_hour, "history": [f"sent to {LADDER[start_step]}"],
             # time from the reading leaving the bedside monitor to this alert existing, in milliseconds
             "latency_ms": round((time.time() - data["sent_at"]) * 1000, 1) if data.get("sent_at") else None}
        m["next_id"] += 1
        m["open"][str(a["id"])] = a
        self.send("dashboard", "alert", {"alert_id": a["id"], "bed": bed, "level": level, "to": LADDER[start_step]},
                  reason=f"{level} alert for {bed} sent to the {LADDER[start_step]}: {reason}")
        self.save(a)

    def save(self, a: dict) -> None:
        self.bus.store.save_alert(a)
        self.bus.emit({"type": "alert", "alert": a})

    async def handle(self, msg: Message) -> None:
        b = msg.body
        if msg.kind == "red_flag":
            # NEWS2 >= 7 is an emergency per RCP guidance: start at the doctor, not the nurse
            emergency = b["news2"]["total"] >= 7
            self.new_alert(b["bed"], "EMERGENCY" if emergency else "URGENT",
                           msg.reason.replace("Fixed rule, alerting now.", "").strip(), b, 1 if emergency else 0)
        elif msg.kind == "risk_alert":
            self.new_alert(b["bed"], "SEPSIS RISK", msg.reason, b)
        elif msg.kind == "nurse_task":
            task = {"bed": b["bed"], "hour": b["hour"], "why": b["why"]}
            self.memory["tasks"] = (self.memory["tasks"] + [task])[-50:]
            self.bus.emit({"type": "task", "task": task})
        elif msg.kind in ("ack", "resolve"):
            a = self.memory["open"].get(str(b["alert_id"]))
            if a:
                if a["status"] in ("NEW", "ESCALATED") and msg.kind in ("ack", "resolve"):
                    a["response_s"] = round(time.time() - a["created"], 1)
                a["status"] = "ACKNOWLEDGED" if msg.kind == "ack" else "RESOLVED"
                a["history"].append(f"{a['status'].lower()} by {b.get('by', 'staff')}")
                if msg.kind == "resolve":
                    self.memory["open"].pop(str(b["alert_id"]))
                self.save(a)
        self.remember()

    async def on_idle(self) -> None:
        now = time.time()
        for a in list(self.memory["open"].values()):
            if a["status"] in ("NEW", "ESCALATED") and now - a["since"] > ESCALATE_AFTER_S and a["step"] < len(LADDER) - 1:
                a["step"] += 1
                a["status"], a["since"], a["notified"] = "ESCALATED", now, LADDER[a["step"]]
                a["history"].append(f"not acknowledged in {ESCALATE_AFTER_S} s: escalated to {LADDER[a['step']]}")
                self.send("dashboard", "escalation", {"alert_id": a["id"], "bed": a["bed"], "to": LADDER[a["step"]]},
                          reason=f"Alert {a['id']} for {a['bed']} was not acknowledged in {ESCALATE_AFTER_S} s: "
                                 f"escalated to the {LADDER[a['step']]}.")
                self.save(a)
                self.remember()
