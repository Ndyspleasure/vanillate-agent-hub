from __future__ import annotations

from ..storage.database import Database, now

WINDOW_SECONDS = 24 * 3600
MODES = ("ai", "human_active", "paused")


def ensure(
    conn, customer_id: str, phone: str | None, ts: int, channel: str = "whatsapp"
) -> None:
    conn.execute(
        "INSERT INTO conversations(customer_id, channel, phone, created_at) VALUES (?,?,?,?) "
        "ON CONFLICT(customer_id) DO UPDATE SET phone=COALESCE(excluded.phone, conversations.phone)",
        (customer_id, channel, phone, ts),
    )


def get(conn, customer_id: str):
    return conn.execute(
        "SELECT * FROM conversations WHERE customer_id=?", (customer_id,)
    ).fetchone()


def touch_inbound(conn, customer_id: str, ts: int) -> None:
    conn.execute(
        "UPDATE conversations SET last_inbound_at=MAX(COALESCE(last_inbound_at,0), ?) WHERE customer_id=?",
        (ts, customer_id),
    )


def touch_outbound(conn, customer_id: str, ts: int) -> None:
    conn.execute(
        "UPDATE conversations SET last_outbound_at=MAX(COALESCE(last_outbound_at,0), ?) WHERE customer_id=?",
        (ts, customer_id),
    )


def set_mode(
    db: Database, conn, customer_id: str, mode: str, reason: str, actor: str
) -> bool:
    """Ubah mode dan catat audit. Mengembalikan True bila berubah."""
    if mode not in MODES:
        raise ValueError(mode)
    row = get(conn, customer_id)
    if row is None:
        return False
    if row["mode"] == mode and row["mode_reason"] == reason:
        return False
    conn.execute(
        "UPDATE conversations SET mode=?, mode_reason=?, mode_actor=?, mode_changed_at=? WHERE customer_id=?",
        (mode, reason, actor, now(), customer_id),
    )
    db.audit(conn, actor, f"mode:{row['mode']}->{mode}", customer_id, reason)
    return True


def window_open(conv, at: int | None = None) -> bool:
    last = conv["last_inbound_at"] if conv else None
    return bool(last) and (at or now()) - last < WINDOW_SECONDS


def recent_messages(conn, customer_id: str, limit: int):
    rows = conn.execute(
        "SELECT direction, content, has_media FROM messages WHERE customer_id=? ORDER BY ts DESC, rowid DESC LIMIT ?",
        (customer_id, limit),
    ).fetchall()
    return list(reversed(rows))
