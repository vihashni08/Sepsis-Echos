"""SQLite storage: the message log, each agent's saved memory, alerts and reports.

Saving memory here is what lets a crashed agent come back exactly where it left off.
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

SCHEMA = """
create table if not exists messages (id integer primary key, time real, ward_hour integer, sender text, receiver text,
                                     kind text, body text, reason text);
create table if not exists memory   (agent text primary key, state text);
create table if not exists alerts   (id integer primary key, bed text, level text, status text, reason text, data text);
create table if not exists reports  (bed text, ward_hour integer, report text, decision text, primary key (bed, ward_hour));
"""


class Store:
    def __init__(self, path: Path | str = ":memory:"):
        self.db = sqlite3.connect(str(path), check_same_thread=False)
        self.db.executescript(SCHEMA)

    def reset(self) -> None:
        self.db.executescript("delete from messages; delete from memory; delete from alerts; delete from reports;")
        self.db.commit()

    def log_message(self, *row) -> None:
        self.db.execute("insert into messages values (?,?,?,?,?,?,?,?)", row)
        self.db.commit()

    def messages(self, limit: int = 200, kinds_hidden=("reading", "auction", "bid", "risk_request", "risk", "tick", "not_awarded", "nurse_task")) -> list[dict]:
        q = f"select * from messages where kind not in ({','.join('?' * len(kinds_hidden))}) order by id desc limit ?"
        cols = ["id", "time", "ward_hour", "sender", "to", "kind", "body", "reason"]
        rows = self.db.execute(q, (*kinds_hidden, limit)).fetchall()
        return [dict(zip(cols, r)) | {"body": json.loads(r[6])} for r in reversed(rows)]

    def save_memory(self, agent: str, state: dict) -> None:
        self.db.execute("insert or replace into memory values (?, ?)", (agent, json.dumps(state, default=float)))
        self.db.commit()

    def load_memory(self, agent: str) -> dict | None:
        row = self.db.execute("select state from memory where agent = ?", (agent,)).fetchone()
        return json.loads(row[0]) if row else None

    def save_alert(self, a: dict) -> None:
        self.db.execute("insert or replace into alerts values (?,?,?,?,?,?)",
                        (a["id"], a["bed"], a["level"], a["status"], a["reason"], json.dumps(a, default=float)))
        self.db.commit()

    def alerts(self) -> list[dict]:
        return [json.loads(r[0]) for r in self.db.execute("select data from alerts order by id desc").fetchall()]

    def save_report(self, bed: str, hour: int, report: dict, decision: dict | None = None) -> None:
        self.db.execute("insert or replace into reports values (?,?,?,?)",
                        (bed, hour, json.dumps(report, default=float), json.dumps(decision) if decision else None))
        self.db.commit()

    def latest_report(self, bed: str) -> dict | None:
        row = self.db.execute("select report, decision from reports where bed = ? order by ward_hour desc limit 1",
                              (bed,)).fetchone()
        if not row:
            return None
        rep = json.loads(row[0])
        rep["decision"] = json.loads(row[1]) if row[1] else None
        return rep
