"""CLI lokal. Dijalankan di komputer yang sama; tidak butuh token karena akses ke berkas DB sudah dibatasi OS."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import maintenance
from .config import Settings
from .conversations import manager
from .knowledge import retriever
from .storage.database import Database


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="python -m customer_service.cli")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init")
    sub.add_parser("reindex")
    sub.add_parser("list")
    for name in ("pause", "resume", "delete", "export"):
        sub.add_parser(name).add_argument("customer_id")
    sub.add_parser("backup")
    sub.add_parser("attention")
    sub.add_parser("ack").add_argument("customer_id")
    sub.add_parser("restore").add_argument("file")
    purge = sub.add_parser("purge")
    purge.add_argument("--days", type=int, required=True)
    a = p.parse_args(argv)
    s = Settings.from_env()
    db = Database(s.db_path)
    db.initialize()
    actor = "admin:cli"
    if a.cmd == "init":
        print(f"database siap di {s.db_path}")
    elif a.cmd == "reindex":
        print(json.dumps(retriever.reindex(db, s.knowledge_dir), indent=2))
    elif a.cmd == "list":
        with db.connect() as c:
            for r in c.execute(
                "SELECT customer_id, mode, mode_reason FROM conversations ORDER BY COALESCE(last_inbound_at,0) DESC"
            ):
                print(r["customer_id"], r["mode"], r["mode_reason"] or "")
    elif a.cmd in ("pause", "resume"):
        mode, reason = (
            ("paused", "admin_pause") if a.cmd == "pause" else ("ai", "admin_resume")
        )
        with db.transaction() as c:
            if manager.get(c, a.customer_id) is None:
                print("pelanggan tidak ditemukan", file=sys.stderr)
                return 1
            manager.set_mode(db, c, a.customer_id, mode, reason, actor)
        print(f"{a.cmd} ok")
    elif a.cmd == "delete":
        print(json.dumps(maintenance.delete_customer(db, a.customer_id, actor)))
    elif a.cmd == "export":
        data = maintenance.export_customer(db, a.customer_id, actor)
        print(
            json.dumps(data, indent=2, ensure_ascii=False)
            if data
            else "tidak ditemukan"
        )
    elif a.cmd == "backup":
        print(maintenance.backup(db, s.backup_dir, s.backup_keep))
    elif a.cmd == "attention":
        with db.connect() as c:
            rows = c.execute(
                "SELECT customer_id, mode, attention_reason FROM conversations WHERE needs_attention=1 ORDER BY attention_at"
            ).fetchall()
        for r in rows:
            print(r["customer_id"], r["mode"], r["attention_reason"])
        print(f"{len(rows)} percakapan butuh admin")
    elif a.cmd == "ack":
        with db.transaction() as c:
            manager.clear_attention(c, a.customer_id)
            db.audit(c, actor, "attention_ack", a.customer_id)
        print("ok")
    elif a.cmd == "restore":
        print(
            "Pastikan layanan berhenti. Cadangan pengaman:",
            maintenance.restore(Path(a.file), s.db_path, s.backup_dir),
        )
    elif a.cmd == "purge":
        print(json.dumps(maintenance.purge_expired(db, a.days)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
