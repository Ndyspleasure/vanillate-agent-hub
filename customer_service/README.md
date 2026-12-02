# Vanillate AI Customer Service

Layanan terpisah dari Agent Hub (`hub/`). Spesifikasi: [`docs/CUSTOMER_SERVICE_SPEC.md`](../docs/CUSTOMER_SERVICE_SPEC.md).
Status dan temuan audit: [`docs/CUSTOMER_SERVICE_AUDIT.md`](../docs/CUSTOMER_SERVICE_AUDIT.md).

**Bawaan aman:** `CS_OUTBOUND_MODE=off`. Layanan menerima webhook, menyusun draf jawaban, dan menyimpannya,
tetapi TIDAK mengirim apa pun ke pelanggan sampai Founder menyetujui staging.

## Menjalankan (Windows PowerShell atau Linux)

```sh
python3.12 -m venv .venv-cs
. .venv-cs/bin/activate            # Windows: .venv-cs\Scripts\Activate.ps1
pip install -r customer_service/requirements.txt
mkdir -p data/customer-service/knowledge
cp customer_service/.env.example data/customer-service/.env   # lalu isi di sana
cp customer_service/knowledge_templates/*.md data/customer-service/knowledge/  # semua draft
python -m customer_service            # 127.0.0.1:8090
```

Supervisor: `pm2 start ecosystem.customer-service.config.js` (terpisah dari `vanillate-agent-hub`).
Untuk autostart Windows ikuti pola `scripts/enable-pm2-login.cmd` dengan nama aplikasi ini.

## Knowledge base

Berkas Markdown di `data/customer-service/knowledge/` dengan front matter `title`, `status`, `last_verified_at`, `source`, `owner`.
Hanya `status: approved` (wajib `last_verified_at`) yang diindeks. Indeks ulang otomatis saat start, atau
`python -m customer_service.cli reindex`.

## Operasi

| Tugas | Perintah |
|---|---|
| Daftar percakapan | `python -m customer_service.cli list` |
| Jeda atau lanjutkan AI | `python -m customer_service.cli pause\|resume <customer_id>` |
| Hapus data satu pelanggan | `python -m customer_service.cli delete <customer_id>` |
| Ekspor satu pelanggan | `python -m customer_service.cli export <customer_id>` |
| Backup online (verifikasi integritas) | `python -m customer_service.cli backup` |
| Retensi manual | `python -m customer_service.cli purge --days N` |
| Kesehatan | `GET http://127.0.0.1:8090/health/ready` |

API admin (`/admin/*`) memakai `Authorization: Bearer $CS_ADMIN_TOKEN` dan tidak boleh diekspos tunnel.
Middleware tambahan menolak (404) setiap permintaan berheader Cloudflare ke jalur selain `/webhooks/sambungan`.

## Rollback

Hentikan proses (`pm2 stop vanillate-customer-service`) lalu nonaktifkan endpoint webhook di dashboard Sambungan.
Tidak ada perubahan pada Agent Hub, VPS, atau nomor WhatsApp yang perlu dibatalkan. Pulihkan DB dengan menyalin
berkas backup ke `data/customer-service/support.sqlite3` saat layanan berhenti.
