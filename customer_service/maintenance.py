"""Penghapusan, ekspor, retensi, dan backup. Tidak ada yang berjalan otomatis tanpa konfigurasi."""

from __future__ import annotations

import os
import shutil
import sqlite3
import time
from pathlib import Path

from .storage.database import SCHEMA_VERSION, Database, now


def delete_customer(db: Database, customer_id: str, actor: str) -> dict:
    with db.transaction() as c:
        n = c.execute(
            "SELECT COUNT(*) n FROM messages WHERE customer_id=?", (customer_id,)
        ).fetchone()["n"]
        # semua event milik pelanggan, termasuk yang diabaikan atau tidak punya pesan terkait
        events = c.execute(
            "DELETE FROM webhook_events WHERE customer_id=?", (customer_id,)
        ).rowcount
        c.execute("DELETE FROM failed_messages WHERE customer_id=?", (customer_id,))
        c.execute("DELETE FROM outbound WHERE customer_id=?", (customer_id,))
        c.execute("DELETE FROM pending_outbound WHERE customer_id=?", (customer_id,))
        # lepaskan pengenal pelanggan dari jejak audit; aksinya tetap tercatat
        c.execute(
            "UPDATE audit_log SET customer_id=NULL WHERE customer_id=?", (customer_id,)
        )
        c.execute(
            "DELETE FROM conversations WHERE customer_id=?", (customer_id,)
        )  # CASCADE pesan dan job
        db.audit(
            c, actor, "customer_deleted", None, f"messages={n} events={events}"
        )  # ID pelanggan tidak disimpan di audit
    return {"deleted_messages": n, "deleted_events": events}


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
    """Hapus pesan, job, event, dan audit lebih tua dari retensi. Tidak menyentuh pengiriman yang belum pasti."""
    if not isinstance(retention_days, int) or retention_days < 1:
        raise ValueError("retention_days harus bilangan bulat >= 1")
    cutoff = now() - retention_days * 86400
    with db.transaction() as c:
        keep = "SELECT customer_id FROM outbound WHERE status IN ('sending','ambiguous') UNION SELECT customer_id FROM pending_outbound"
        m = c.execute(
            f"DELETE FROM messages WHERE ts<? AND customer_id NOT IN ({keep})",
            (cutoff,),
        ).rowcount  # job ikut CASCADE
        c.execute(
            "DELETE FROM outbound WHERE created_at<? AND status IN ('sent','failed')",
            (cutoff,),
        )
        e = c.execute(
            "DELETE FROM webhook_events WHERE received_at<?", (cutoff,)
        ).rowcount
        c.execute("DELETE FROM audit_log WHERE at<?", (cutoff,))
        c.execute("DELETE FROM failed_messages WHERE created_at<?", (cutoff,))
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


def backup(db: Database, backup_dir: Path, keep: int = 7) -> Path:
    """Backup online SQLite ke folder terpisah, diverifikasi, izin hanya pemilik, dan dirotasi.

    Backup berisi chat: jangan disinkronkan ke GitHub atau folder publik. Backup lama masih memuat data yang
    sudah dihapus per pelanggan sampai terotasi; atur `keep` agar tidak melebihi retensi yang disetujui.
    """
    backup_dir.mkdir(parents=True, exist_ok=True)
    target = backup_dir / f"support-{time.time_ns()}.sqlite3"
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
    try:
        os.chmod(target, 0o600)  # di Windows batasi lewat ACL folder
    except OSError:
        pass
    for old in sorted(backup_dir.glob("support-*.sqlite3"))[:-keep]:
        old.unlink()
    return target


def restore(backup_file: Path, db_path: Path, safety_dir: Path) -> Path:
    """Pulihkan backup. Layanan HARUS berhenti. Berkas aktif disimpan dulu sebagai cadangan pengaman."""
    probe = sqlite3.connect(f"file:{backup_file}?mode=ro", uri=True)
    try:
        if probe.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise RuntimeError("backup rusak")
        if probe.execute("PRAGMA user_version").fetchone()[0] != SCHEMA_VERSION:
            raise RuntimeError("versi skema backup tidak cocok")
    finally:
        probe.close()
    safety_dir.mkdir(parents=True, exist_ok=True)
    safety = safety_dir / f"pre-restore-{time.time_ns()}.sqlite3"
    if db_path.exists():
        src, dst = sqlite3.connect(db_path), sqlite3.connect(safety)
        try:
            src.backup(dst)
        finally:
            dst.close()
            src.close()
    for suffix in ("", "-wal", "-shm"):
        Path(str(db_path) + suffix).unlink(missing_ok=True)
    shutil.copy2(backup_file, db_path)
    return safety
