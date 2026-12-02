from __future__ import annotations

import sqlite3
import time

from fastapi import APIRouter, Request
from fastapi.concurrency import run_in_threadpool

from ..knowledge import retriever
from ..queue import store

router = APIRouter()


@router.get("/health/live")
def live():
    return {"status": "live"}


def _snapshot(app):
    out = {
        "database": False,
        "queue": {},
        "checkpoints": {},
        "attention": 0,
        "oldest_attention": None,
        "stale_docs": [],
    }
    try:
        with app.db.connect() as c:
            c.execute("SELECT 1").fetchone()
            out["database"] = True
            for r in c.execute("SELECT name, value FROM checkpoints"):
                out["checkpoints"][r["name"]] = r["value"]
        out["queue"] = store.counts(app.db)
        with app.db.connect() as c:
            row = c.execute(
                "SELECT COUNT(*) n, MIN(attention_at) oldest FROM conversations WHERE needs_attention=1"
            ).fetchone()
            out["attention"], out["oldest_attention"] = row["n"], row["oldest"]
            out["ambiguous"] = c.execute(
                "SELECT COUNT(*) n FROM outbound WHERE status='ambiguous'"
            ).fetchone()["n"]
        out["stale_docs"] = retriever.stale_documents(
            app.db, app.settings.knowledge_max_age_days
        )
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
    oldest = snap["oldest_attention"]
    if oldest and (time.time() - oldest) / 60 > s.attention_alarm_minutes:
        alarms.append("attention_waiting")
    if snap.get("ambiguous"):
        alarms.append("ambiguous_outbound")
    if snap["stale_docs"]:
        alarms.append("stale_knowledge")
    return {
        "status": "ready" if all(checks.values()) else "degraded",
        "checks": checks,
        "alarms": alarms,
        "queue": snap["queue"],
        "attention_waiting": snap["attention"],
        "oldest_attention_at": oldest,
        "stale_documents": snap["stale_docs"],
        "outbound_mode": s.outbound_mode,
        "last_event_at": cp.get("last_event_at"),
        "last_reply_at": cp.get("last_reply_at"),
        "knowledge_indexed_at": cp.get("knowledge_indexed_at"),
        "signature_failures": int(cp.get("signature_failures", 0)),
        "now": int(time.time()),
    }
