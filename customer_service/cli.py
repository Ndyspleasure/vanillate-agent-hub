"""CLI lokal. Dijalankan di komputer yang sama; tidak butuh token karena akses ke berkas DB sudah dibatasi OS."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from . import maintenance
from .config import Settings
from .conversations import manager
from .knowledge import retriever
from .storage.database import Database


def preflight(s: Settings, db: Database) -> list[tuple[str, str]]:
    """Pemeriksaan sebelum staging BACA-SAJA. Tidak memakai jaringan dan tidak mengirim apa pun."""
    out: list[tuple[str, str]] = []

    def check(ok: bool, good: str, bad: str, level: str = "FAIL") -> None:
        out.append(("OK" if ok else level, good if ok else bad))

    check(
        s.outbound_mode == "off",
        "outbound OFF",
        "CS_OUTBOUND_MODE harus off untuk staging baca-saja",
    )
    check(
        bool(s.webhook_secret),
        "webhook secret terisi",
        "CS_SAMBUNGAN_WEBHOOK_SECRET kosong",
    )
    check(
        len(s.admin_token) >= 16,
        "token admin cukup panjang",
        "CS_ADMIN_TOKEN kosong atau kurang dari 16 karakter",
    )
    check(
        s.host in ("127.0.0.1", "localhost", "::1"),
        "bind loopback",
        "host bukan loopback",
    )
    check(bool(s.ollama_model), "model Ollama diatur", "CS_OLLAMA_MODEL kosong", "WARN")
    check(
        not s.api_key,
        "API key kosong (tidak diperlukan saat baca-saja)",
        "API key terisi: tidak dipakai selama outbound OFF",
        "WARN",
    )
    check(
        s.capture_dir is not None,
        "capture payload aktif",
        "CS_CAPTURE_DIR belum diatur (perlu untuk fixture nyata)",
        "WARN",
    )
    check(
        s.retention_days is None or s.retention_days >= 1,
        "retensi valid atau mati",
        "retensi tidak valid",
    )
    from .knowledge import loader

    docs, errors = loader.load_all(s.knowledge_dir)
    active = [d for d in docs if d.status == "approved"]
    check(
        not errors,
        "dokumen knowledge valid",
        f"{len(errors)} dokumen knowledge bermasalah",
    )
    check(
        bool(active),
        f"{len(active)} dokumen knowledge aktif",
        "belum ada dokumen knowledge aktif (semua jawaban akan dieskalasikan)",
        "WARN",
    )
    with db.connect() as c:
        n = c.execute("SELECT COUNT(*) n FROM outbound").fetchone()["n"]
    check(
        n == 0,
        "belum ada catatan pengiriman",
        f"{n} catatan pengiriman sudah ada: bukan database staging baca-saja",
        "WARN",
    )
    return out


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
    sub.add_parser("preflight")
    drafts = sub.add_parser("drafts")
    drafts.add_argument("--limit", type=int, default=10)
    sub.add_parser("setup")
    sub.add_parser("ack").add_argument("customer_id")
    sub.add_parser("restore").add_argument("file")
    purge = sub.add_parser("purge")
    purge.add_argument("--days", type=int, required=True)
    a = p.parse_args(argv)
    if a.cmd == "setup":  # sebelum membaca konfigurasi: .env belum tentu ada
        from .setup_local import run_setup

        data_dir = Path(os.environ.get("CS_DATA_DIR", "data/customer-service"))
        for line in run_setup(data_dir, Path(__file__).parent):
            print(line)
        return 0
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
    elif a.cmd == "preflight":
        results = preflight(s, db)
        for level, msg in results:
            print(f"[{level}] {msg}")
        return 1 if any(level == "FAIL" for level, _ in results) else 0
    elif a.cmd == "drafts":
        # Hanya untuk dilihat Founder di PC ini: memuat teks pesan pelanggan. Jangan dibagikan.
        with db.connect() as c:
            rows = c.execute(
                "SELECT j.id, j.status, j.reason, j.attempts, j.llm_ms, j.draft, m.content "
                "FROM jobs j JOIN messages m USING(message_id) ORDER BY j.id DESC LIMIT ?",
                (max(1, a.limit),),
            ).fetchall()
        for r in rows:
            print(
                f"--- job {r['id']} [{r['status']}] alasan={r['reason'] or '-'} percobaan={r['attempts']} llm_ms={r['llm_ms'] or '-'}"
            )
            print("Pertanyaan:", (r["content"] or "(tanpa teks)")[:300])
            print("Draf      :", r["draft"] or "(belum ada draf)")
        print(f"{len(rows)} job. Isi ini memuat pesan pelanggan: jangan dibagikan.")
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
