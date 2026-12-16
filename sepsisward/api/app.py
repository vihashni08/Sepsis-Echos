"""The web server.

  /ws/device   the bedside monitors stream readings in here (a separate program; see sepsisward/devices)
  /ws          the dashboard listens here: every agent message, bed update, alert and report, as it happens
  /api/...     the dashboard's actions. Each one becomes a message on the bus (or a clock control for the devices),
               so the agents stay in charge of their own decisions.

Run:  .venv/bin/python -m sepsisward.api.app        then open http://localhost:8000
By default the server also starts the bedside-monitor program as a separate process. Set DEVICES=external to run the
devices yourself (for example on another computer).
"""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from sepsisward.agents.bus import Message
from sepsisward.api.pdf import handover_pdf, report_pdf
from sepsisward.runtime import Runtime

ROOT = Path(__file__).resolve().parents[2]
WEB = ROOT / "web"
PORT = int(os.environ.get("PORT", 8000))
rt: Runtime | None = None
clients: set[asyncio.Queue] = set()


@asynccontextmanager
async def lifespan(app: FastAPI):
    global rt
    rt = Runtime(beds=int(os.environ.get("BEDS", 8)))
    rt.bus.listeners.append(lambda ev: [q.put_nowait(ev) for q in list(clients)])
    await rt.start()
    devices = None
    if os.environ.get("DEVICES", "internal") != "external":
        devices = subprocess.Popen([sys.executable, "-m", "sepsisward.devices.bedside_monitor",
                                    "--server", f"ws://127.0.0.1:{PORT}/ws/device", "--beds", str(len(rt.beds))], cwd=ROOT)
    yield
    if devices:
        devices.terminate()
    await rt.stop()


app = FastAPI(title="Sepsis Ward Agents", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=WEB), name="static")


@app.get("/")
def index():
    return FileResponse(WEB / "index.html")


# ---- sockets -------------------------------------------------------------------------------------------------------------
@app.websocket("/ws")
async def ws(socket: WebSocket):
    await socket.accept()
    q: asyncio.Queue = asyncio.Queue()
    clients.add(q)
    try:
        await socket.send_json({"type": "hello", "beds": rt.beds, "state": snapshot()})
        while True:
            await socket.send_json(await q.get())
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        clients.discard(q)


@app.websocket("/ws/device")
async def device(socket: WebSocket):
    await socket.accept()
    gw = rt.gateway
    gw.device = socket
    try:
        await gw.control()                          # tell the devices the current clock settings
        while True:
            await gw.from_device(json.loads(await socket.receive_text()))
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        if gw.device is socket:
            gw.device = None
            rt.bus.send_note("devices", "Bedside monitors went offline.")
            gw.emit_clock()


def snapshot() -> dict:
    return {**rt.gateway.clock(), "agents": rt.supervisor.status(), "alerts": rt.store.alerts()[:200],
            "messages": rt.store.messages(200), "alert_line": rt.model.alert_line,
            "coordinator": rt.supervisor.agents["coordinator"].summary(), "reports": rt.store.list_reports(100)}


@app.get("/api/state")
async def state():
    return snapshot()


# ---- clock and devices ---------------------------------------------------------------------------------------------------
class Control(BaseModel):
    action: str                      # play | pause | step | speed
    seconds_per_hour: float | None = None


@app.post("/api/control")
async def control(c: Control):
    gw = rt.gateway
    if c.action == "play":
        await gw.control(running=True)
    elif c.action == "pause":
        await gw.control(running=False)
    elif c.action == "step":
        await gw.control(step=True)
    elif c.action == "speed":
        await gw.control(seconds_per_hour=c.seconds_per_hour)
    return gw.clock()


class Bedside(BaseModel):
    bed: str
    values: dict[str, float]


@app.post("/api/bedside")
async def bedside(b: Bedside):
    if b.bed not in rt.beds:
        raise HTTPException(404, "no such bed")
    rt.gateway.bedside(b.bed, b.values)
    return {"ok": True}


# ---- alerts and agents ---------------------------------------------------------------------------------------------------
@app.get("/api/alerts")
async def alerts():
    return rt.store.alerts()


@app.post("/api/alerts/{alert_id}/{action}")
async def alert_action(alert_id: int, action: str):
    if action not in ("ack", "resolve"):
        raise HTTPException(400, "action must be ack or resolve")
    rt.bus.send(Message(sender="dashboard", to="alert_agent", kind=action, body={"alert_id": alert_id, "by": "nurse"},
                        reason=f"Staff {'acknowledged' if action == 'ack' else 'resolved'} alert {alert_id}."))
    return {"ok": True}


@app.get("/api/messages")
async def messages(limit: int = 300):
    return rt.store.messages(limit)


@app.post("/api/agents/{name}/kill")
async def kill(name: str):
    if name not in rt.supervisor.agents:
        raise HTTPException(404, "no such agent")
    rt.supervisor.kill(name)
    return {"ok": True}


# ---- reports -------------------------------------------------------------------------------------------------------------
@app.post("/api/report/{bed}")
async def request_report(bed: str):
    rt.bus.send(Message(sender="dashboard", to=f"monitor_{bed}", kind="report_request", body={"why": "requested on screen by a clinician"},
                        reason=f"Doctor asked for a decision report on {bed}."))
    return {"ok": True}


@app.post("/api/handover")
async def request_handover():
    rt.bus.send(Message(sender="dashboard", to="care_planner", kind="handover_request", body={"beds": rt.beds},
                        reason="Shift handover requested."))
    return {"ok": True}


@app.get("/api/reports")
async def list_reports():
    return rt.store.list_reports()


@app.get("/api/reports/latest/{bed}")
async def latest(bed: str):
    rep = rt.store.latest_report(bed)
    if not rep:
        raise HTTPException(404, "no report yet")
    return rep


@app.get("/api/reports/{report_id}")
async def get_report(report_id: str):
    rep = rt.store.report(report_id)
    if not rep:
        raise HTTPException(404, "no such report")
    return rep


@app.get("/api/reports/{report_id}/pdf")
async def get_pdf(report_id: str):
    rep = rt.store.report(report_id)
    if not rep:
        raise HTTPException(404, "no such report")
    pdf = handover_pdf(rep) if report_id.startswith("H") else report_pdf(rep)
    return Response(pdf, media_type="application/pdf", headers={"Content-Disposition": f'attachment; filename="{report_id}.pdf"'})


class Decision(BaseModel):
    agree: bool
    note: str = ""
    clinician: str = "Doctor on call"


@app.post("/api/reports/{report_id}/decision")
async def decide(report_id: str, d: Decision):
    rep = rt.store.report(report_id)
    if not rep or report_id.startswith("H"):
        raise HTTPException(404, "no such patient report")
    bed = rep["bed"]
    rt.store.save_report(bed, report_id, {k: v for k, v in rep.items() if k != "decision"},
                         {"agree": d.agree, "note": d.note, "clinician": d.clinician})
    triggers = rt.supervisor.agents[f"monitor_{bed}"].memory.get("triggers_checked", [])
    rt.bus.send(Message(sender="dashboard", to="coordinator", kind="clinician_decision",
                        body={"bed": bed, "agree": d.agree, "note": d.note, "triggers": triggers[-3:]},
                        reason=f"{d.clinician} {'accepted' if d.agree else 'overrode'} report {report_id} for {bed}"
                               f"{': ' + d.note if d.note else ''}."))
    return {"ok": True}


# ---- model performance ---------------------------------------------------------------------------------------------------
@app.get("/api/performance")
async def performance():
    out = {}
    for name in ("model_results", "curves", "validation_more"):
        p = ROOT / "reports" / f"{name}.json"
        out[name] = json.loads(p.read_text()) if p.exists() else None
    out["alert_line"] = rt.model.alert_line
    return out


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=PORT, log_level="warning")
