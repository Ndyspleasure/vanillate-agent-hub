from __future__ import annotations

import sqlite3

from ..conversations import handover, manager
from ..sambungan.schemas import Event
from ..storage.database import Database, now

LEASE_SECONDS = 720  # harus lebih besar dari CS_OLLAMA_TIMEOUT bawaan (600)


def ingest_event(db: Database, event: Event, idle_resume_seconds: int = 0) -> str:
    """Simpan event, pesan, dan job dalam SATU transaksi. Dipanggil sebelum ACK 2xx."""
    with db.transaction() as conn:
        dup = conn.execute(
            "SELECT 1 FROM webhook_events WHERE delivery_id=? OR (idempotency_key IS NOT NULL AND idempotency_key=?)",
            (event.event_id, event.idempotency_key),
        ).fetchone()
        if dup:
            return "duplicate"
        outcome = _apply(db, conn, event, idle_resume_seconds)
        conn.execute(
            "INSERT INTO webhook_events(delivery_id, idempotency_key, event_type, message_id, customer_id, received_at, outcome) VALUES (?,?,?,?,?,?,?)",
            (
                event.event_id,
                event.idempotency_key,
                event.event_type,
                event.message_id,
                event.customer_id,
                now(),
                outcome,
            ),
        )
        db.checkpoint_set(conn, "last_event_at", str(now()))
        return outcome


def _apply(db: Database, conn, e: Event, idle_resume_seconds: int = 0) -> str:
    if e.channel != "whatsapp":
        return "ignored"
    if e.event_type == "message.received":
        return _inbound(db, conn, e, idle_resume_seconds)
    if e.event_type == "message.sent":
        return _outbound(db, conn, e)
    if e.event_type == "message.failed":
        return _failed(db, conn, e)
    status = "delivered" if e.event_type == "message.delivered" else "read"
    conn.execute(  # status gagal tidak boleh tertimpa event yang terlambat atau tidak berurutan
        "UPDATE messages SET status=? WHERE message_id=? AND status<>'failed'",
        (status, e.message_id),
    )
    return "recorded"


def _failed(db: Database, conn, e: Event) -> str:
    """Pesan gagal terkirim. Bisa tiba sebelum atau sesudah respons API; hasilnya sama: tidak pernah 'sent'."""
    conn.execute(
        "INSERT OR IGNORE INTO failed_messages(message_id, customer_id, created_at) VALUES (?,?,?)",
        (e.message_id, e.customer_id, now()),
    )
    conn.execute(
        "UPDATE messages SET status='failed' WHERE message_id=?", (e.message_id,)
    )
    row = conn.execute(
        "SELECT id, job_id FROM outbound WHERE message_id=?", (e.message_id,)
    ).fetchone()
    if row:  # respons API sudah tercatat: koreksi hasilnya
        conn.execute(
            "UPDATE outbound SET status='failed', updated_at=? WHERE id=?",
            (now(), row["id"]),
        )
        if row["job_id"]:
            conn.execute(
                "UPDATE jobs SET status='failed', reason='delivery_failed', updated_at=? WHERE id=?",
                (now(), row["job_id"]),
            )
        manager.set_attention(conn, e.customer_id, "delivery_failed")
    return "recorded"


def record_inbound(
    db: Database,
    conn,
    e_customer: str,
    phone,
    message_id,
    message_type,
    content,
    has_media,
    ts,
    origin,
    idle_resume_seconds: int = 0,
) -> bool:
    """Sisipkan pesan masuk dan job. False bila message_id sudah ada (duplikat)."""
    manager.ensure(conn, e_customer, phone, ts)
    try:
        conn.execute(
            "INSERT INTO messages(message_id, customer_id, direction, sender_type, message_type, content, has_media, status, ts, origin) "
            "VALUES (?,?, 'inbound','customer',?,?,?, 'received',?,?)",
            (message_id, e_customer, message_type, content, int(has_media), ts, origin),
        )
    except sqlite3.IntegrityError:
        return False
    manager.touch_inbound(conn, e_customer, ts)
    if idle_resume_seconds:
        handover.resume_if_idle(db, conn, e_customer, idle_resume_seconds)
    conv = manager.get(conn, e_customer)
    status, reason = (
        ("queued", None)
        if conv["mode"] == "ai"
        else ("skipped", f"mode_{conv['mode']}")
    )
    if conv["mode"] == "paused":  # pelanggan masih menunggu dan AI tidak akan menjawab
        manager.set_attention(conn, e_customer, "customer_waiting", keep_existing=True)
    conn.execute(
        "INSERT INTO jobs(message_id, customer_id, status, reason, created_at, updated_at) VALUES (?,?,?,?,?,?)",
        (message_id, e_customer, status, reason, now(), now()),
    )
    return True


def _inbound(db, conn, e: Event, idle_resume_seconds: int = 0) -> str:
    if e.direction != "inbound":
        return "ignored"
    created = record_inbound(
        db,
        conn,
        e.customer_id,
        e.phone,
        e.message_id,
        e.message_type,
        e.content,
        e.has_media,
        e.ts,
        "webhook",
        idle_resume_seconds,
    )
    return "queued" if created else "ignored"


def _outbound(db, conn, e: Event) -> str:
    if e.direction != "outbound":
        return "ignored"
    manager.ensure(conn, e.customer_id, e.phone, e.ts)
    verdict = handover.handle_outbound(
        db, conn, e.customer_id, e.message_id, e.sender_type, e.ts
    )
    conn.execute(
        "INSERT OR IGNORE INTO messages(message_id, customer_id, direction, sender_type, message_type, content, has_media, status, ts, origin) "
        "VALUES (?,?, 'outbound',?,?,?,?, 'sent',?, 'webhook')",
        (
            e.message_id,
            e.customer_id,
            e.sender_type,
            e.message_type,
            e.content,
            int(e.has_media),
            e.ts,
        ),
    )
    if conn.execute(
        "SELECT 1 FROM failed_messages WHERE message_id=?", (e.message_id,)
    ).fetchone():
        conn.execute(
            "UPDATE messages SET status='failed' WHERE message_id=?", (e.message_id,)
        )
    manager.touch_outbound(conn, e.customer_id, e.ts)
    return "recorded" if verdict in ("own", "pending") else "takeover"


def claim_next(db: Database, max_attempts: int, lease: int = LEASE_SECONDS):
    """Klaim satu job. Job lebih lama milik pelanggan yang sama diganti oleh yang terbaru."""
    t = now()
    with db.transaction() as conn:
        # job kedaluwarsa lease: kembalikan ke antrean atau gagalkan
        conn.execute(
            "UPDATE jobs SET status='failed', reason='lease_expired_max_attempts', updated_at=? "
            "WHERE status='processing' AND lease_until<? AND attempts>=?",
            (t, t, max_attempts),
        )
        conn.execute(
            "UPDATE jobs SET status='queued', updated_at=? WHERE status='processing' AND lease_until<?",
            (t, t),
        )
        job = conn.execute(
            "SELECT * FROM jobs WHERE status='queued' AND run_after<=? ORDER BY id LIMIT 1",
            (t,),
        ).fetchone()
        if not job:
            return None
        newer = conn.execute(
            "SELECT id FROM jobs WHERE customer_id=? AND status='queued' AND id>? ORDER BY id DESC LIMIT 1",
            (job["customer_id"], job["id"]),
        ).fetchone()
        if newer:
            conn.execute(
                "UPDATE jobs SET status='skipped', reason='superseded', updated_at=? WHERE id=?",
                (t, job["id"]),
            )
            return claim_next_inner(conn, newer["id"], t, lease)
        return claim_next_inner(conn, job["id"], t, lease)


def claim_next_inner(conn, job_id: int, t: int, lease: int = LEASE_SECONDS):
    conn.execute(
        "UPDATE jobs SET status='processing', attempts=attempts+1, lease_until=?, updated_at=? WHERE id=?",
        (t + lease, t, job_id),
    )
    # semua job lebih lama pelanggan yang sama sudah tidak relevan
    cust = conn.execute(
        "SELECT customer_id FROM jobs WHERE id=?", (job_id,)
    ).fetchone()["customer_id"]
    conn.execute(
        "UPDATE jobs SET status='skipped', reason='superseded', updated_at=? WHERE customer_id=? AND status='queued' AND id<?",
        (t, cust, job_id),
    )
    row = conn.execute(
        "SELECT j.*, m.content, m.has_media, m.message_type, m.ts AS msg_ts FROM jobs j JOIN messages m USING(message_id) WHERE j.id=?",
        (job_id,),
    ).fetchone()
    return row


def finish(
    db: Database, job_id: int, status: str, reason: str | None = None, **extra
) -> None:
    with db.transaction() as conn:
        conn.execute(
            "UPDATE jobs SET status=?, reason=?, lease_until=NULL, updated_at=?, "
            "model=COALESCE(?, model), llm_ms=COALESCE(?, llm_ms), draft=COALESCE(?, draft) WHERE id=?",
            (
                status,
                reason,
                now(),
                extra.get("model"),
                extra.get("llm_ms"),
                extra.get("draft"),
                job_id,
            ),
        )


def retry_later(
    db: Database, job_id: int, delay: int, category: str, max_attempts: int
) -> str:
    with db.transaction() as conn:
        attempts = conn.execute(
            "SELECT attempts FROM jobs WHERE id=?", (job_id,)
        ).fetchone()["attempts"]
        if attempts >= max_attempts:
            conn.execute(
                "UPDATE jobs SET status='failed', reason=?, lease_until=NULL, updated_at=? WHERE id=?",
                (category, now(), job_id),
            )
            cust = conn.execute(
                "SELECT customer_id FROM jobs WHERE id=?", (job_id,)
            ).fetchone()["customer_id"]
            manager.set_attention(
                conn, cust, f"job_failed:{category}"
            )  # pelanggan tak terjawab: admin harus tahu
            return "failed"
        conn.execute(
            "UPDATE jobs SET status='queued', reason=?, run_after=?, lease_until=NULL, updated_at=? WHERE id=?",
            (category, now() + delay, now(), job_id),
        )
        return "queued"


def counts(db: Database) -> dict:
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT status, COUNT(*) n FROM jobs GROUP BY status"
        ).fetchall()
    return {r["status"]: r["n"] for r in rows}
