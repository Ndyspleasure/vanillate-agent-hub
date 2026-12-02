"""Deteksi admin takeover. Prinsip: bila asal pesan keluar tidak terbukti milik AI, jeda AI."""

from __future__ import annotations

import hashlib

from ..storage.database import Database, now
from . import manager

HUMAN_SENDERS = {"business_app", "agent"}
SENDING_GRACE = 180  # detik: webhook bisa tiba sebelum respons API kita tercatat


def content_hash(content: str | None) -> str:
    return hashlib.sha256((content or "").strip().encode()).hexdigest()


def is_own_outbound(
    conn, customer_id: str, message_id: str, content: str | None
) -> bool:
    row = conn.execute(
        "SELECT 1 FROM outbound WHERE message_id=?", (message_id,)
    ).fetchone()
    if row:
        return True
    row = conn.execute(
        "SELECT id FROM outbound WHERE customer_id=? AND message_id IS NULL AND status IN ('sending','ambiguous') "
        "AND content_hash=? AND created_at>=?",
        (customer_id, content_hash(content), now() - SENDING_GRACE),
    ).fetchone()
    if row:
        conn.execute(
            "UPDATE outbound SET message_id=?, status='sent', updated_at=? WHERE id=?",
            (message_id, now(), row["id"]),
        )
        return True
    return False


def handle_outbound(
    db: Database,
    conn,
    customer_id: str,
    message_id: str,
    content: str | None,
    sender_type: str | None,
) -> str:
    """Kembalikan 'own', 'human' atau 'unverified' dan terapkan jeda AI bila perlu."""
    if is_own_outbound(conn, customer_id, message_id, content):
        return "own"
    if (sender_type or "").lower() in HUMAN_SENDERS:
        manager.set_mode(
            db,
            conn,
            customer_id,
            "human_active",
            f"admin:{sender_type}",
            "system:webhook",
        )
        return "human"
    manager.set_mode(
        db, conn, customer_id, "human_active", "unverified_outbound", "system:webhook"
    )
    return "unverified"
