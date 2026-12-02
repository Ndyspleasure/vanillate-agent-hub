from __future__ import annotations

import json
import logging
import sqlite3
import time

from fastapi import APIRouter, Request, Response
from fastapi.concurrency import run_in_threadpool

from ..queue import store
from ..sambungan import signatures
from ..sambungan.schemas import InvalidEvent, parse_event

router = APIRouter()
log = logging.getLogger("cs.webhook")


class RateLimiter:
    """Token bucket global sederhana. Di belakang tunnel semua klien berbagi satu IP."""

    def __init__(self, per_minute: int):
        self.capacity, self.rate = per_minute, per_minute / 60.0
        self.tokens, self.at = float(per_minute), time.monotonic()

    def allow(self) -> bool:
        t = time.monotonic()
        self.tokens = min(self.capacity, self.tokens + (t - self.at) * self.rate)
        self.at = t
        if self.tokens >= 1:
            self.tokens -= 1
            return True
        return False


def _count(db, name: str):
    with db.transaction() as c:
        db.bump(c, name)


@router.post("/webhooks/sambungan")
async def receive(request: Request):
    app = request.app.state.cs
    if not app.limiter.allow():
        return Response(status_code=429, headers={"Retry-After": "30"})
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > app.settings.max_body_bytes:
        return Response(status_code=413)
    raw = b""
    async for chunk in request.stream():
        raw += chunk
        if len(raw) > app.settings.max_body_bytes:
            return Response(status_code=413)
    signature = request.headers.get("x-sambungan-signature", "")
    if not signatures.verify(app.settings.webhook_secret, raw, signature):
        await run_in_threadpool(_count, app.db, "signature_failures")
        log.warning("webhook ditolak: signature tidak valid")
        return Response(status_code=401)
    try:
        event = parse_event(
            request.headers.get("x-sambungan-event", ""),
            request.headers.get("x-sambungan-delivery", ""),
            request.headers.get("x-sambungan-idempotency-key"),
            json.loads(raw),
        )
    except (InvalidEvent, ValueError):
        # Tanda tangan sah tetapi bentuk tak dikenal: 2xx agar provider tidak mengulang tanpa henti.
        await run_in_threadpool(_count, app.db, "invalid_events")
        return Response(status_code=202)
    try:
        outcome = await run_in_threadpool(store.ingest_event, app.db, event)
    except (sqlite3.Error, OSError):
        log.error("gagal commit event %s", event.event_id)
        return Response(status_code=503, headers={"Retry-After": "60"})
    log.info("event=%s type=%s outcome=%s", event.event_id, event.event_type, outcome)
    return {"ok": True, "outcome": outcome}
