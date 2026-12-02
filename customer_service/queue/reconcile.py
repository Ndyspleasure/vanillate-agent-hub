"""Rekonsiliasi lewat Message History API: pesan terlewat, takeover, dan pengiriman ambigu."""

from __future__ import annotations

import logging
from datetime import datetime, timezone

from ..conversations import handover, manager
from ..sambungan.client import SambunganError
from ..sambungan.schemas import InvalidEvent, parse_ts
from ..storage.database import Database, now
from . import store

log = logging.getLogger("cs.reconcile")
# Pada Message History, status terkirim yang cocok dengan id pengiriman boleh menjadi bukti.
HISTORY_SENT_STATUSES = {"sent", "delivered", "read"}
OVERLAP = 300


def _iso(ts: int) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def reconcile_history(db: Database, client) -> dict:
    """Tarik riwayat sejak checkpoint. Pertama kali: hanya pasang checkpoint, jangan impor masa lalu."""
    with db.connect() as c:
        since = db.checkpoint_get(c, "history_since")
    if since is None:
        with db.transaction() as c:
            db.checkpoint_set(c, "history_since", str(now()))
        return {"initialized": True, "imported": 0}
    start = int(since) - OVERLAP
    stats = {"imported": 0, "takeover": 0, "seen": 0}
    newest = int(since)
    try:
        items = list(client.history(since=_iso(start)))
    except SambunganError as exc:
        log.warning("history gagal: %s", type(exc).__name__)
        return {**stats, "error": True}
    for item in items:  # terlama dahulu
        stats["seen"] += 1
        try:
            ts = parse_ts(item.get("timestamp"))
            mid, cid = str(item["id"]), str(item["customer_id"])
        except (InvalidEvent, KeyError, TypeError):
            continue
        newest = max(newest, ts)
        direction = str(item.get("direction", "")).lower()
        contact = item.get("contact") or {}
        content = item.get("content")
        mtype = str(item.get("message_type", "text")).lower()
        with db.transaction() as conn:
            if direction == "inbound":
                if now() - ts < manager.WINDOW_SECONDS:
                    if store.record_inbound(
                        db,
                        conn,
                        cid,
                        contact.get("phone_number"),
                        mid,
                        mtype,
                        content,
                        bool(item.get("media_url")) or mtype != "text",
                        ts,
                        "history",
                    ):
                        stats["imported"] += 1
            elif direction == "outbound":
                manager.ensure(conn, cid, contact.get("phone_number"), ts)
                verdict = handover.handle_outbound(
                    db, conn, cid, mid, item.get("sender_type"), ts
                )
                conn.execute(
                    "INSERT OR IGNORE INTO messages(message_id, customer_id, direction, sender_type, message_type, content, status, ts, origin) "
                    "VALUES (?,?, 'outbound',?,?,?, 'sent',?, 'history')",
                    (mid, cid, item.get("sender_type"), mtype, content, ts),
                )
                manager.touch_outbound(conn, cid, ts)
                if verdict in ("human", "unverified"):
                    stats["takeover"] += 1
    with db.transaction() as c:
        db.checkpoint_set(c, "history_since", str(newest))
        db.checkpoint_set(c, "last_reconcile_at", str(now()))
    return stats


def mark_stale_sending(db: Database, older_than: int = 120) -> int:
    """Pengiriman yang tertinggal 'sending' (proses mati setelah memanggil API) hasilnya tidak diketahui."""
    with db.transaction() as c:
        return c.execute(
            "UPDATE outbound SET status='ambiguous', updated_at=? WHERE status='sending' AND created_at<?",
            (now(), now() - older_than),
        ).rowcount


def reconcile_ambiguous(db: Database, client, give_up_after: int = 900) -> dict:
    """Cocokkan pengiriman ambigu dengan riwayat. Tidak pernah mengirim ulang.

    Syarat cocok: arah keluar, `sender_type` == 'business' (asal API), isi sama, dan id belum dipakai.
    Pesan manual berisi sama (`business_app` atau `agent`) TIDAK dianggap pesan AI.
    """
    out = {"sent": 0, "failed": 0, "pending": 0}
    mark_stale_sending(db)
    with db.connect() as c:
        rows = c.execute(
            "SELECT * FROM outbound WHERE status='ambiguous' ORDER BY id"
        ).fetchall()
    for row in rows:
        try:
            items = list(
                client.history(
                    since=_iso(row["created_at"] - 60), customer_id=row["customer_id"]
                )
            )
        except SambunganError:
            out["pending"] += 1
            continue
        with db.transaction() as conn:
            claimed = {
                r["message_id"]
                for r in conn.execute(
                    "SELECT message_id FROM outbound WHERE message_id IS NOT NULL"
                )
            }
            known = row["message_id"]
            if (
                known
            ):  # id sudah diketahui dari respons API: cocokkan lewat id, bukan isi
                found = next((i for i in items if str(i.get("id")) == known), None)
                state = str((found or {}).get("status", "")).lower()
                if found and state == "failed":
                    conn.execute(
                        "UPDATE outbound SET status='failed', updated_at=? WHERE id=?",
                        (now(), row["id"]),
                    )
                    if row["job_id"]:
                        conn.execute(
                            "UPDATE jobs SET status='failed', reason='delivery_failed', updated_at=? WHERE id=?",
                            (now(), row["job_id"]),
                        )
                    manager.set_attention(conn, row["customer_id"], "delivery_failed")
                    handover.settle_pending(db, conn, row["customer_id"], set())
                    out["failed"] += 1
                    continue
                if found and state in HISTORY_SENT_STATUSES:
                    conn.execute(
                        "UPDATE outbound SET status='sent', updated_at=? WHERE id=?",
                        (now(), row["id"]),
                    )
                    if row["job_id"]:
                        conn.execute(
                            "UPDATE jobs SET status='sent', reason='reconciled', updated_at=? WHERE id=?",
                            (now(), row["job_id"]),
                        )
                    handover.settle_pending(db, conn, row["customer_id"], {known})
                    out["sent"] += 1
                    continue
            match = (
                None
                if known
                else next(
                    (
                        i
                        for i in items
                        if str(i.get("direction", "")).lower() == "outbound"
                        and str(i.get("sender_type", "")).lower() == handover.API_SENDER
                        and str(i.get("status", "")).lower() in HISTORY_SENT_STATUSES
                        and handover.content_hash(i.get("content"))
                        == row["content_hash"]
                        and str(i.get("id")) not in claimed
                    ),
                    None,
                )
            )
            if match:
                mid = str(match["id"])
                conn.execute(
                    "UPDATE outbound SET message_id=?, status='sent', updated_at=? WHERE id=?",
                    (mid, now(), row["id"]),
                )
                if row["job_id"]:
                    conn.execute(
                        "UPDATE jobs SET status='sent', reason='reconciled', updated_at=? WHERE id=?",
                        (now(), row["job_id"]),
                    )
                handover.settle_pending(db, conn, row["customer_id"], {mid})
                out["sent"] += 1
            elif now() - row["created_at"] > give_up_after:
                conn.execute(
                    "UPDATE outbound SET status='failed', updated_at=? WHERE id=?",
                    (now(), row["id"]),
                )
                db.audit(
                    conn,
                    "system:reconcile",
                    "send_not_delivered",
                    None,
                    f"outbound={row['id']}",
                )
                manager.set_attention(conn, row["customer_id"], "reply_not_delivered")
                handover.settle_pending(db, conn, row["customer_id"], set())
                out["failed"] += 1
            else:
                out["pending"] += 1
    return out
