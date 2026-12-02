from __future__ import annotations

import json
import re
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


def _capture(settings, headers, payload, reason: str | None = None) -> None:
    """Simpan bentuk payload TERSANITASI (tanpa nomor, nama, isi, atau ID asli) untuk fixture nyata."""
    from ..sanitize import (
        KNOWN_HEADERS,
        SAFE_HEADER_NAME,
        assert_clean,
        sanitize_payload,
    )

    directory = settings.capture_dir
    directory.mkdir(parents=True, exist_ok=True)
    if len(list(directory.glob("*.json"))) >= CAPTURE_LIMIT:
        return
    raw_headers = dict(headers)
    allowed = settings.capture_allow_headers
    result = sanitize_payload(payload, raw_headers, extra_headers=allowed)
    # Bantuan lokal untuk Founder (hanya di log PC ini): nama header x-sambungan-... yang belum terdaftar dan
    # berbentuk aman (huruf saja). Nama lain hanya dihitung. Daftarkan lewat CS_CAPTURE_ALLOW_HEADERS bila perlu.
    unknown = [
        str(n).lower()
        for n in raw_headers
        if str(n).lower().startswith("x-sambungan-")
        and str(n).lower() not in KNOWN_HEADERS | allowed
        and str(n).lower() != "x-sambungan-signature"
    ]
    if unknown:
        names = [n for n in unknown if SAFE_HEADER_NAME.fullmatch(n)]
        log.info(
            "header x-sambungan-* belum terdaftar: %s (+%d nama lain disamarkan)",
            ", ".join(sorted(names)) or "-",
            len(unknown) - len(names),
        )
    if reason:  # alasan parser menolak: nama pemeriksaan saja, tanpa nilai apa pun dari pelanggan
        result["parse_error"] = reason
    text = json.dumps(result, indent=2, ensure_ascii=False)
    if assert_clean(
        payload, text, raw_headers, extra_headers=allowed
    ):  # pagar terakhir: jangan tulis bila ada yang bocor
        log.warning("tangkapan dibatalkan: sanitasi tidak bersih")
        return
    kind = (
        result["payload"].get("event_type")
        if isinstance(result["payload"], dict)
        else None
    )
    kind = (
        re.sub(r"[^a-z0-9]+", "_", str(kind or "unknown").lower()).strip("_")
        or "unknown"
    )
    name = f"{int(time.time() * 1000)}-{'invalid-' if reason else ''}{kind}.json"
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
    except ValueError:
        parsed = None
    try:
        if parsed is None:
            raise InvalidEvent("json")
        event = parse_event(
            request.headers.get("x-sambungan-event", ""),
            request.headers.get("x-sambungan-delivery", ""),
            request.headers.get("x-sambungan-idempotency-key"),
            parsed,
        )
    except InvalidEvent as exc:
        # Tanda tangan sah tetapi bentuk tak dikenal: 2xx agar provider tidak mengulang tanpa henti.
        # Alasan hanya berisi nama pemeriksaan (mis. "timestamp"), tidak pernah nilai dari pelanggan.
        reason = str(exc)[:60]
        log.warning("event bertanda tangan sah tetapi tidak dikenali: %s", reason)
        await run_in_threadpool(_count, app.db, "invalid_events")
        if app.settings.capture_dir and isinstance(parsed, (dict, list)):
            try:
                await run_in_threadpool(
                    _capture, app.settings, request.headers, parsed, reason
                )
            except OSError:
                log.warning("gagal menyimpan tangkapan tersanitasi")
        return Response(status_code=202)
    if event.delivery_header != "match":
        log.warning(
            "header X-Sambungan-Delivery %s; event diproses memakai event_id payload",
            event.delivery_header,
        )
        await run_in_threadpool(_count, app.db, "delivery_header_anomalies")
    if app.settings.capture_dir:
        try:
            await run_in_threadpool(_capture, app.settings, request.headers, parsed)
        except OSError:
            log.warning("gagal menyimpan tangkapan tersanitasi")
    try:
        outcome = await run_in_threadpool(
            store.ingest_event,
            app.db,
            event,
            int(app.settings.human_idle_resume_hours * 3600),
        )
    except (sqlite3.Error, OSError):
        log.error("gagal commit event %s", event.event_id)
        return Response(status_code=503, headers={"Retry-After": "60"})
    log.info("event=%s type=%s outcome=%s", event.event_id, event.event_type, outcome)
    return {"ok": True, "outcome": outcome}
