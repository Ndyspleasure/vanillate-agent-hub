from __future__ import annotations

import sqlite3
import time

from fastapi import APIRouter, Request
from fastapi.concurrency import run_in_threadpool

from ..queue import store

router = APIRouter()


@router.get("/health/live")
def live():
    return {"status": "live"}


def _snapshot(app):
    out = {"database": False, "queue": {}, "checkpoints": {}}
    try:
        with app.db.connect() as c:
            c.execute("SELECT 1").fetchone()
            out["database"] = True
            for r in c.execute("SELECT name, value FROM checkpoints"):
                out["checkpoints"][r["name"]] = r["value"]
        out["queue"] = store.counts(app.db)
    except sqlite3.Error:
        pass
    return out


@router.get("/health/ready")
async def ready(request: Request):
    app = request.app.state.cs
    snap = await run_in_threadpool(_snapshot, app)
    ollama = await app.ollama.available()
    s = app.settings
    checks = {
        "database": snap["database"],
        "sambungan_configured": bool(s.webhook_secret and s.api_key),
        "ollama": ollama,
    }
    queued = snap["queue"].get("queued", 0)
    alarms = []
    if not ollama:
        alarms.append("ollama_unavailable")
    if queued > 20:
        alarms.append("queue_backlog")
    cp = snap["checkpoints"]
    return {
        "status": "ready" if all(checks.values()) else "degraded",
        "checks": checks,
        "alarms": alarms,
        "queue": snap["queue"],
        "outbound_mode": s.outbound_mode,
        "last_event_at": cp.get("last_event_at"),
        "last_reply_at": cp.get("last_reply_at"),
        "knowledge_indexed_at": cp.get("knowledge_indexed_at"),
        "signature_failures": int(cp.get("signature_failures", 0)),
        "now": int(time.time()),
    }
