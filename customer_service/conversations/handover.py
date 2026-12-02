"""Deteksi admin takeover.

Bukti kepemilikan pesan AI yang dipakai, berurutan:
  1. `message_id` yang dikembalikan API kirim kita (tercatat di tabel `outbound`).
  2. Konfirmasi `sender_type` dari Message History (`business` = lewat API kita) HANYA untuk menyelesaikan
     pengiriman ambigu, dan hanya bersama kecocokan isi sebagai penyaring kandidat.
Isi pesan yang sama TIDAK pernah cukup sebagai bukti. Pesan manual dengan teks identik tetap dianggap manual.

Bila asal tidak terbukti: AI dijeda dan percakapan ditandai untuk diperiksa admin (fail-safe).
"""

from __future__ import annotations

import hashlib

from ..storage.database import Database, now
from . import manager

HUMAN_SENDERS = {"business_app", "agent"}
API_SENDER = "business"  # asal "API / lainnya" pada Message History


def content_hash(content: str | None) -> str:
    return hashlib.sha256((content or "").strip().encode()).hexdigest()


def in_flight(conn, customer_id: str) -> bool:
    """Ada pengiriman AI yang sedang berlangsung atau hasilnya belum terbukti (ambigu atau tidak terkonfirmasi)."""
    return (
        conn.execute(
            "SELECT 1 FROM outbound WHERE customer_id=? AND (status='ambiguous' OR (status='sending' AND message_id IS NULL)) LIMIT 1",
            (customer_id,),
        ).fetchone()
        is not None
    )


def is_own(conn, message_id: str) -> bool:
    return (
        conn.execute(
            "SELECT 1 FROM outbound WHERE message_id=?", (message_id,)
        ).fetchone()
        is not None
    )


def _pause_unverified(db: Database, conn, customer_id: str, reason: str) -> None:
    manager.set_mode(db, conn, customer_id, "human_active", reason, "system:webhook")
    manager.set_attention(conn, customer_id, reason)


def handle_outbound(
    db: Database,
    conn,
    customer_id: str,
    message_id: str,
    sender_type: str | None,
    ts: int,
) -> str:
    """Kembalikan 'own', 'human', 'pending' atau 'unverified'."""
    if is_own(conn, message_id):
        return "own"
    if (sender_type or "").lower() in HUMAN_SENDERS:
        manager.set_mode(
            db,
            conn,
            customer_id,
            "human_active",
            f"admin:{sender_type.lower()}",
            "system:webhook",
        )
        return "human"
    if in_flight(conn, customer_id):
        # Webhook bisa tiba sebelum respons API kita tercatat. Tunda keputusan, jangan menebak dari isi.
        conn.execute(
            "INSERT OR IGNORE INTO pending_outbound(message_id, customer_id, created_at) VALUES (?,?,?)",
            (message_id, customer_id, ts),
        )
        return "pending"
    _pause_unverified(db, conn, customer_id, "unverified_outbound")
    return "unverified"


def settle_pending(db: Database, conn, customer_id: str, own_ids: set[str]) -> int:
    """Pengiriman selesai. Id milik kita dilepas; sisanya terbukti BUKAN dari kita, jadi AI dijeda."""
    rows = conn.execute(
        "SELECT message_id FROM pending_outbound WHERE customer_id=?", (customer_id,)
    ).fetchall()
    foreign = [r["message_id"] for r in rows if r["message_id"] not in own_ids]
    conn.execute("DELETE FROM pending_outbound WHERE customer_id=?", (customer_id,))
    if foreign:
        _pause_unverified(db, conn, customer_id, "admin_during_send")
    return len(foreign)


def resume_if_idle(db: Database, conn, customer_id: str, idle_seconds: int) -> bool:
    """Kembalikan percakapan ke AI bila admin yang memegangnya sudah diam cukup lama.

    Dicek malas saat pelanggan menulis (tanpa timer atau polling). Yang dilepas: penanganan admin terbukti
    ('admin:*') dan pesan keluar yang tidak bisa dibuktikan milik AI ('unverified*'), karena pada Coexistence
    pengirim lain selain AI hanyalah admin. Penahanan sistem karena pelanggan meminta manusia
    ('needs_human*') ikut dilepas, tetapi tanda perhatian untuk admin TETAP ada. Jeda manual (admin_pause)
    tidak pernah dilepas otomatis.
    """
    conv = manager.get(conn, customer_id)
    if conv is None:
        return False
    reason = conv["mode_reason"] or ""
    held_by_admin = conv["mode"] == "human_active" and reason.startswith(
        ("admin:", "unverified")
    )
    held_by_system = conv["mode"] == "paused" and reason.startswith("needs_human")
    if not (held_by_admin or held_by_system):
        return False
    row = conn.execute(
        "SELECT MAX(ts) AS t FROM messages WHERE customer_id=? AND direction='outbound' "
        "AND COALESCE(sender_type, '') != 'ai'",
        (customer_id,),
    ).fetchone()
    last_human = max(row["t"] or 0, conv["mode_changed_at"] or 0)
    if not last_human or now() - last_human < idle_seconds:
        return False
    return manager.set_mode(db, conn, customer_id, "ai", "idle_resume", "system:idle")
