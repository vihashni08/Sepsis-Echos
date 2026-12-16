"""Alert and Escalation agent. Goal: make sure every alert is seen by someone who can act.

Alerts come from Bed Monitors (red_flag, risk_alert); nurse tasks come from the Nurse Coordinator.
Each alert goes to the bedside nurse first. If nobody acknowledges it in time it climbs the ladder on its own:
    nurse -> doctor -> rapid response team (RRT)
It checks its timers every second, even when no message arrives (on_idle), so an ignored alert cannot be forgotten.
Status: NEW -> ACKNOWLEDGED -> RESOLVED, or ESCALATED along the way.
One alert per bed: repeats update it; a more serious trigger upgrades it and sounds it again.
It closes by itself when the Bed Monitor reports the patient has been under every threshold for 2 ICU hours.
"""
from __future__ import annotations

import time

from sepsisward.agents.base import Agent
from sepsisward.agents.bus import Message

LADDER = ["bedside nurse", "doctor on call", "rapid response team"]
SEVERITY = {"SEPSIS RISK": 1, "URGENT": 2, "EMERGENCY": 3}
ESCALATE_AFTER_S = 30          # real seconds before climbing one step (short so it shows in a demo)


class AlertAgent(Agent):
    goal = "Make sure every alert is seen"

    def initial_memory(self) -> dict:
        return {"next_id": 1, "open": {}, "tasks": []}

    def new_alert(self, bed: str, level: str, reason: str, data: dict, start_step: int = 0) -> None:
        """One alert per bed. A new trigger for a bed that already has an alert updates that alert; it only
        re-sounds (back to NEW) if it is more serious than what staff have already seen."""
        m = self.memory
        for a in m["open"].values():
            if a["bed"] != bed:
                continue
            a["reasons"][level] = reason
            a["data"] = data
            if SEVERITY[level] > SEVERITY[a["level"]]:
                a["level"], a["reason"] = level, reason
                a["status"], a["since"] = "NEW", time.time()
                a["step"] = max(a["step"], start_step)
                a["notified"] = LADDER[a["step"]]
                a["history"].append(f"upgraded to {level}: sent to {a['notified']}")
                self.send("dashboard", "alert", {"alert_id": a["id"], "bed": bed, "level": level, "to": a["notified"]},
                          reason=f"{bed}'s alert upgraded to {level}: {reason}")
            else:
                a["repeats"] = a.get("repeats", 0) + 1
            self.save(a)
            return
        a = {"id": m["next_id"], "bed": bed, "level": level, "reason": reason, "reasons": {level: reason},
             "data": data, "status": "NEW", "repeats": 0,
             "step": start_step, "notified": LADDER[start_step], "since": time.time(), "created": time.time(),
             "ward_hour": self.bus.clock_hour, "history": [f"sent to {LADDER[start_step]}"],
             # time from the reading leaving the bedside monitor to this alert existing, in milliseconds
             "latency_ms": round((time.time() - data["sent_at"]) * 1000, 1) if data.get("sent_at") else None}
        m["next_id"] += 1
        m["open"][str(a["id"])] = a
        self.send("dashboard", "alert", {"alert_id": a["id"], "bed": bed, "level": level, "to": LADDER[start_step]},
                  reason=f"{level} alert for {bed} sent to the {LADDER[start_step]}: {reason}")
        self.save(a)

    def close(self, a: dict, how: str, by: str) -> None:
        a["status"], a["closed_how"] = "RESOLVED", how
        a["history"].append(f"resolved ({how}) by {by}")
        self.memory["open"].pop(str(a["id"]), None)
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
        elif msg.kind == "all_clear":
            for a in [a for a in self.memory["open"].values() if a["bed"] == b["bed"]]:
                self.close(a, "patient improved" if b.get("why") == "improved" else "patient left", "the Bed Monitor")
        elif msg.kind in ("ack", "resolve"):
            a = self.memory["open"].get(str(b["alert_id"]))
            if a:
                if a["status"] in ("NEW", "ESCALATED") and "response_s" not in a:
                    a["response_s"] = round(time.time() - a["created"], 1)
                if msg.kind == "resolve":
                    self.close(a, "by staff", b.get("by", "staff"))
                else:
                    a["status"] = "ACKNOWLEDGED"
                    a["history"].append(f"acknowledged by {b.get('by', 'staff')}")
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
