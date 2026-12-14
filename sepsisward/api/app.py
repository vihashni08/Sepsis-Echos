"""The web server: serves the dashboard, streams every event over a WebSocket, and takes the dashboard's actions.

Actions never change an agent directly. Each one is turned into a message on the bus (or a ward clock control), so the
agents stay in charge of their own decisions.

Run:  .venv/bin/python -m sepsisward.api.app        then open http://localhost:8000
"""
from __future__ import annotations

import asyncio
import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from sepsisward.agents.bus import Message
from sepsisward.api.pdf import report_pdf
from sepsisward.runtime import Runtime

WEB = Path(__file__).resolve().parents[2] / "web"
rt: Runtime | None = None
clients: set[asyncio.Queue] = set()


@asynccontextmanager
async def lifespan(app: FastAPI):
    global rt
    rt = Runtime(beds=int(os.environ.get("BEDS", 8)), seconds_per_hour=float(os.environ.get("SECONDS_PER_HOUR", 3)))
    rt.bus.listeners.append(lambda ev: [q.put_nowait(ev) for q in list(clients)])
    await rt.start()
    yield
    await rt.stop()


app = FastAPI(title="Sepsis Ward Agents", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=WEB), name="static")


@app.get("/")
def index():
    return FileResponse(WEB / "index.html")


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


def snapshot() -> dict:
    return {"hour": rt.ward.hour, "running": rt.ward.running, "seconds_per_hour": rt.ward.seconds_per_hour,
            "agents": rt.supervisor.status(), "alerts": rt.store.alerts()[:50], "messages": rt.store.messages(150),
            "alert_line": rt.model.alert_line, "coordinator": rt.supervisor.agents["coordinator"].summary()}


@app.get("/api/state")
async def state():
    return snapshot()


class Control(BaseModel):
    action: str                      # play | pause | step | speed
    seconds_per_hour: float | None = None


@app.post("/api/control")
async def control(c: Control):
    w = rt.ward
    if c.action == "play":
        w.running = True
    elif c.action == "pause":
        w.running = False
    elif c.action == "step":
        await w.step()
    elif c.action == "speed" and c.seconds_per_hour:
        w.seconds_per_hour = max(0.5, min(c.seconds_per_hour, 30))
    rt.bus.emit({"type": "clock", "hour": w.hour, "running": w.running, "seconds_per_hour": w.seconds_per_hour})
    return {"ok": True}


class Bedside(BaseModel):
    bed: str
    values: dict[str, float]


@app.post("/api/bedside")
async def bedside(b: Bedside):
    if b.bed not in rt.beds:
        raise HTTPException(404, "no such bed")
    rt.ward.bedside(b.bed, b.values)
    return {"ok": True}


@app.post("/api/alerts/{alert_id}/{action}")
async def alert_action(alert_id: int, action: str):
    if action not in ("ack", "resolve"):
        raise HTTPException(400, "action must be ack or resolve")
    rt.bus.send(Message(sender="dashboard", to="alert_agent", kind=action, body={"alert_id": alert_id, "by": "nurse"},
                        reason=f"Staff {'acknowledged' if action == 'ack' else 'resolved'} alert {alert_id}."))
    return {"ok": True}


@app.post("/api/agents/{name}/kill")
async def kill(name: str):
    if name not in rt.supervisor.agents:
        raise HTTPException(404, "no such agent")
    rt.supervisor.kill(name)
    return {"ok": True}


@app.post("/api/report/{bed}")
async def request_report(bed: str):
    rt.bus.send(Message(sender="dashboard", to=f"monitor_{bed}", kind="report_request", body={"why": "requested by a doctor"},
                        reason=f"Doctor asked for a decision report on {bed}."))
    return {"ok": True}


@app.get("/api/report/{bed}")
async def get_report(bed: str):
    rep = rt.store.latest_report(bed)
    if not rep:
        raise HTTPException(404, "no report yet")
    return rep


@app.get("/api/report/{bed}/pdf")
async def get_report_pdf(bed: str):
    rep = rt.store.latest_report(bed)
    if not rep:
        raise HTTPException(404, "no report yet")
    return Response(report_pdf(rep), media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="SBAR_{bed.replace(" ", "")}_h{rep["ward_hour"]}.pdf"'})


class Decision(BaseModel):
    agree: bool
    note: str = ""


@app.post("/api/report/{bed}/decision")
async def decide(bed: str, d: Decision):
    rep = rt.store.latest_report(bed)
    if not rep:
        raise HTTPException(404, "no report yet")
    rt.store.save_report(bed, rep["ward_hour"], {k: v for k, v in rep.items() if k != "decision"},
                         {"agree": d.agree, "note": d.note})
    triggers = rt.supervisor.agents[f"monitor_{bed}"].memory.get("triggers_checked", [])
    rt.bus.send(Message(sender="dashboard", to="coordinator", kind="clinician_decision",
                        body={"bed": bed, "agree": d.agree, "note": d.note, "triggers": triggers[-3:]},
                        reason=f"Doctor {'accepted' if d.agree else 'overrode'} the report for {bed}"
                               f"{': ' + d.note if d.note else ''}."))
    return {"ok": True}


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=int(os.environ.get("PORT", 8000)))
