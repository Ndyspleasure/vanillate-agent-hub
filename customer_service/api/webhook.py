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
CAPTURE_LIMIT = 50  # jumlah maksimum berkas tangkapan agar folder tidak membengkak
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


def _capture(settings, headers, payload) -> None:
    """Simpan bentuk payload TERSANITASI (tanpa nomor, nama, isi, atau ID asli) untuk fixture nyata."""
    from ..sanitize import assert_clean, sanitize_payload

    directory = settings.capture_dir
    directory.mkdir(parents=True, exist_ok=True)
    if len(list(directory.glob("*.json"))) >= CAPTURE_LIMIT:
        return
    raw_headers = dict(headers)
    result = sanitize_payload(payload, raw_headers)
    text = json.dumps(result, indent=2, ensure_ascii=False)
    if assert_clean(
        payload, text, raw_headers
    ):  # pagar terakhir: jangan tulis bila ada yang bocor
        log.warning("tangkapan dibatalkan: sanitasi tidak bersih")
        return
    name = f"{int(time.time() * 1000)}-{str(payload.get('event_type', 'unknown')).replace('.', '_')}.json"
    (directory / name).write_text(text + "\n", encoding="utf-8")


@router.post("/webhooks/sambungan")
async def receive(request: Request):
    app = request.app.state.cs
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
        # Pembatas khusus kegagalan: banjir tanda tangan palsu tidak boleh menghalangi event sah.
        await run_in_threadpool(_count, app.db, "signature_failures")
        log.warning("webhook ditolak: signature tidak valid")
        if not app.fail_limiter.allow():
            return Response(status_code=429, headers={"Retry-After": "60"})
        return Response(status_code=401)
    if not app.limiter.allow():
        return Response(status_code=429, headers={"Retry-After": "30"})
    try:
        parsed = json.loads(raw)
        event = parse_event(
            request.headers.get("x-sambungan-event", ""),
            request.headers.get("x-sambungan-delivery", ""),
            request.headers.get("x-sambungan-idempotency-key"),
            parsed,
        )
    except (InvalidEvent, ValueError):
        # Tanda tangan sah tetapi bentuk tak dikenal: 2xx agar provider tidak mengulang tanpa henti.
        await run_in_threadpool(_count, app.db, "invalid_events")
        return Response(status_code=202)
    if app.settings.capture_dir:
        try:
            await run_in_threadpool(_capture, app.settings, request.headers, parsed)
        except OSError:
            log.warning("gagal menyimpan tangkapan tersanitasi")
    try:
        outcome = await run_in_threadpool(store.ingest_event, app.db, event)
    except (sqlite3.Error, OSError):
        log.error("gagal commit event %s", event.event_id)
        return Response(status_code=503, headers={"Retry-After": "60"})
    log.info("event=%s type=%s outcome=%s", event.event_id, event.event_type, outcome)
    return {"ok": True, "outcome": outcome}
