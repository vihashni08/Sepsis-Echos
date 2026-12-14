"""SQLite storage: the message log, each agent's saved memory, alerts and reports.

Saving memory here is what lets a crashed agent come back exactly where it left off.
"""
from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path

SCHEMA = """
create table if not exists messages (id integer primary key, time real, ward_hour integer, sender text, receiver text,
                                     kind text, body text, reason text);
create table if not exists memory   (agent text primary key, state text);
create table if not exists alerts   (id integer primary key, bed text, level text, status text, reason text, data text);
create table if not exists reports  (id text primary key, bed text, created real, report text, decision text);
"""


class Store:
    def __init__(self, path: Path | str = ":memory:"):
        self.db = sqlite3.connect(str(path), check_same_thread=False)
        cols = [r[1] for r in self.db.execute("pragma table_info(reports)").fetchall()]
        if cols and "created" not in cols:          # file made by an older version: rebuild that table
            self.db.execute("drop table reports")
        self.db.executescript(SCHEMA)

    def reset(self) -> None:
        self.db.executescript("delete from messages; delete from memory; delete from alerts; delete from reports;")
        self.db.commit()

    def log_message(self, *row) -> None:
        self.db.execute("insert into messages values (?,?,?,?,?,?,?,?)", row)
        self.db.commit()

    def messages(self, limit: int = 200, kinds_hidden=("reading", "hour", "snapshot", "snapshot_request", "auction", "bid", "risk_request", "risk", "tick", "not_awarded", "nurse_task")) -> list[dict]:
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

    def save_report(self, bed: str, report_id: str, report: dict, decision: dict | None = None) -> None:
        self.db.execute("insert or replace into reports values (?,?,?,?,?)",
                        (report_id, bed, time.time(), json.dumps(report, default=float),
                         json.dumps(decision) if decision else None))
        self.db.commit()

    def _rep(self, row) -> dict | None:
        if not row:
            return None
        rep = json.loads(row[0])
        rep["decision"] = json.loads(row[1]) if row[1] else None
        return rep

    def report(self, report_id: str) -> dict | None:
        return self._rep(self.db.execute("select report, decision from reports where id = ?", (report_id,)).fetchone())

    def latest_report(self, bed: str) -> dict | None:
        return self._rep(self.db.execute("select report, decision from reports where bed = ? order by created desc limit 1",
                                         (bed,)).fetchone())

    def list_reports(self, limit: int = 200) -> list[dict]:
        rows = self.db.execute("select id, bed, created, report, decision from reports order by created desc limit ?",
                               (limit,)).fetchall()
        out = []
        for rid, bed, created, rep, dec in rows:
            r = json.loads(rep)
            summary = r.get("summary", {})
            out.append({"id": rid, "bed": bed, "created": created, "kind": "handover" if bed == "WARD" else "patient",
                        "level": summary.get("level"), "headline": summary.get("headline") or
                        f"Shift handover: {r.get('counts', {})}", "patient": r.get("header", {}).get("patient"),
                        "trigger": r.get("header", {}).get("trigger"), "icu_hour": r.get("header", {}).get("icu_hour", r.get("icu_hour")),
                        "decision": json.loads(dec) if dec else None})
        return out
