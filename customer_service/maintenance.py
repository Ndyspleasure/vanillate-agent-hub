"""Penghapusan, ekspor, retensi, dan backup. Tidak ada yang berjalan otomatis tanpa konfigurasi."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from .storage.database import Database, now


def delete_customer(db: Database, customer_id: str, actor: str) -> dict:
    with db.transaction() as c:
        n = c.execute(
            "SELECT COUNT(*) n FROM messages WHERE customer_id=?", (customer_id,)
        ).fetchone()["n"]
        c.execute(
            "DELETE FROM webhook_events WHERE message_id IN (SELECT message_id FROM messages WHERE customer_id=?)",
            (customer_id,),
        )
        c.execute("DELETE FROM outbound WHERE customer_id=?", (customer_id,))
        c.execute(
            "DELETE FROM conversations WHERE customer_id=?", (customer_id,)
        )  # CASCADE pesan dan job
        db.audit(
            c, actor, "customer_deleted", None, f"messages={n}"
        )  # ID pelanggan tidak disimpan di audit
    return {"deleted_messages": n}


def export_customer(db: Database, customer_id: str, actor: str) -> dict | None:
    with db.transaction() as c:
        conv = c.execute(
            "SELECT * FROM conversations WHERE customer_id=?", (customer_id,)
        ).fetchone()
        if conv is None:
            return None
        msgs = c.execute(
            "SELECT message_id, direction, sender_type, message_type, content, ts FROM messages WHERE customer_id=? ORDER BY ts",
            (customer_id,),
        ).fetchall()
        db.audit(c, actor, "customer_exported", customer_id, f"messages={len(msgs)}")
    return {"conversation": dict(conv), "messages": [dict(m) for m in msgs]}


def purge_expired(db: Database, retention_days: int) -> dict:
    """Hapus pesan, job, event lebih tua dari retensi. Percakapan tanpa pesan ikut dibersihkan."""
    cutoff = now() - retention_days * 86400
    with db.transaction() as c:
        m = c.execute(
            "DELETE FROM messages WHERE ts<?", (cutoff,)
        ).rowcount  # job ikut via CASCADE
        c.execute("DELETE FROM outbound WHERE created_at<?", (cutoff,))
        e = c.execute(
            "DELETE FROM webhook_events WHERE received_at<?", (cutoff,)
        ).rowcount
        c.execute(
            "DELETE FROM conversations WHERE customer_id NOT IN (SELECT customer_id FROM messages) AND created_at<?",
            (cutoff,),
        )
        db.audit(
            c,
            "system:retention",
            "purge",
            None,
            f"messages={m} events={e} days={retention_days}",
        )
    return {"messages": m, "events": e}


def backup(db: Database, backup_dir: Path) -> Path:
    """Backup online SQLite ke folder terpisah. Tidak boleh disinkronkan ke GitHub."""
    backup_dir.mkdir(parents=True, exist_ok=True)
    target = backup_dir / f"support-{now()}.sqlite3"
    src = sqlite3.connect(db.path)
    dst = sqlite3.connect(target)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    check = sqlite3.connect(target)
    try:
        if check.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            target.unlink()
            raise RuntimeError("backup gagal verifikasi")
    finally:
        check.close()
    return target
