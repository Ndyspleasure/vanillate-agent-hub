"""Penyiapan awal di komputer lokal: folder data, template contoh knowledge (tidak aktif), dan .env aman.

Tidak mengisi secret apa pun. Hanya membuat CS_ADMIN_TOKEN acak (tinggal di berkas lokal, tidak dicetak).
Tidak pernah menimpa .env atau dokumen knowledge yang sudah ada.
"""

from __future__ import annotations

import os
import secrets
import shutil
from pathlib import Path

ENV_TEMPLATE = """# Dibuat oleh `python -m customer_service.cli setup`. Berkas ini hanya ada di komputer ini (diabaikan Git).
# ISI SENDIRI nilai yang kosong. Jangan kirim isi berkas ini lewat chat.

# Dari dashboard Sambungan (Developers, Webhooks) setelah endpoint didaftarkan.
CS_SAMBUNGAN_WEBHOOK_SECRET=
# JANGAN diisi selama staging baca-saja. Service ini tidak boleh mengirim pesan.
CS_SAMBUNGAN_API_KEY=
CS_WHATSAPP_PHONE_NUMBER_ID=
# Dibuat acak oleh setup. Untuk API admin: Authorization: Bearer <nilai ini>.
CS_ADMIN_TOKEN={admin_token}
# Isi sesuai hasil `ollama list` (nama dan tag model yang benar-benar terpasang).
CS_OLLAMA_MODEL=

# Staging baca-saja: outbound HARUS off. Mengubahnya butuh persetujuan tertulis Founder.
CS_OUTBOUND_MODE=off
CS_ALLOWLIST=

# Retensi pesan lokal 30 hari (usulan yang disetujui). Hapus baris ini untuk mematikan penghapusan otomatis.
CS_RETENTION_DAYS=30
CS_KNOWLEDGE_MAX_AGE_DAYS=90
CS_ATTENTION_ALARM_MINUTES=15
CS_BACKUP_KEEP=7

# Menyimpan bentuk payload TERSANITASI untuk fixture nyata. Hapus baris ini setelah selesai mengambil payload.
CS_CAPTURE_DIR={capture_dir}
"""


def run_setup(data_dir: Path, package_dir: Path) -> list[str]:
    """Kembalikan daftar pesan untuk pengguna. Idempoten dan tidak menimpa apa pun."""
    data_dir = Path(data_dir)
    notes: list[str] = []
    for name in ("knowledge", "captures", "backups", "logs"):
        (data_dir / name).mkdir(parents=True, exist_ok=True)
    notes.append(f"folder data siap: {data_dir}")

    copied = 0
    for template in sorted((package_dir / "knowledge_templates").glob("*.md")):
        # Folder berawalan "_" tidak pernah dipakai AI: template berisi teks isian, bukan fakta.
        target = data_dir / "knowledge" / "_contoh" / template.name
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.exists():
            shutil.copyfile(template, target)
            copied += 1
    notes.append(
        f"{copied} template contoh disalin ke knowledge/_contoh (tidak dipakai AI; salin dan isi sebagai dokumen baru di folder knowledge)"
    )

    env_path = data_dir / ".env"
    if env_path.exists():
        notes.append(f".env sudah ada dan TIDAK diubah: {env_path}")
    else:
        env_path.write_text(
            ENV_TEMPLATE.format(
                admin_token=secrets.token_urlsafe(32),
                capture_dir=(data_dir / "captures").as_posix(),
            ),
            encoding="utf-8",
        )
        try:
            os.chmod(env_path, 0o600)
        except OSError:
            pass  # Windows: batasi lewat ACL (skrip scripts/cs-setup.ps1 melakukannya)
        notes.append(f".env dibuat: {env_path}")
        notes.append(
            "ISI SENDIRI: CS_SAMBUNGAN_WEBHOOK_SECRET dan CS_OLLAMA_MODEL. Biarkan API key kosong dan outbound off."
        )
    notes.append("lanjut: python -m customer_service.cli preflight")
    return notes
