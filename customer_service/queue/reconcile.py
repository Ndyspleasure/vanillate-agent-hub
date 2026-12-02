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
                    db, conn, cid, mid, content, item.get("sender_type")
                )
                conn.execute(
                    "INSERT OR IGNORE INTO messages(message_id, customer_id, direction, sender_type, message_type, content, status, ts, origin) "
                    "VALUES (?,?, 'outbound',?,?,?, 'sent',?, 'history')",
                    (mid, cid, item.get("sender_type"), mtype, content, ts),
                )
                manager.touch_outbound(conn, cid, ts)
                if verdict != "own":
                    stats["takeover"] += 1
    with db.transaction() as c:
        db.checkpoint_set(c, "history_since", str(newest))
        db.checkpoint_set(c, "last_reconcile_at", str(now()))
    return stats


def reconcile_ambiguous(db: Database, client, give_up_after: int = 900) -> dict:
    """Cocokkan pengiriman ambigu dengan riwayat. Tidak pernah mengirim ulang."""
    out = {"sent": 0, "failed": 0, "pending": 0}
    with db.connect() as c:
        rows = c.execute("SELECT * FROM outbound WHERE status='ambiguous'").fetchall()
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
        match = next(
            (
                i
                for i in items
                if str(i.get("direction", "")).lower() == "outbound"
                and handover.content_hash(i.get("content")) == row["content_hash"]
            ),
            None,
        )
        with db.transaction() as conn:
            if match:
                conn.execute(
                    "UPDATE outbound SET message_id=?, status='sent', updated_at=? WHERE id=?",
                    (str(match["id"]), now(), row["id"]),
                )
                if row["job_id"]:
                    conn.execute(
                        "UPDATE jobs SET status='sent', reason='reconciled', updated_at=? WHERE id=?",
                        (now(), row["job_id"]),
                    )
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
                    row["customer_id"],
                    f"outbound={row['id']}",
                )
                out["failed"] += 1
            else:
                out["pending"] += 1
    return out
