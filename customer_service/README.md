# Vanillate AI Customer Service

Layanan terpisah dari Agent Hub (`hub/`). Spesifikasi: [`docs/CUSTOMER_SERVICE_SPEC.md`](../docs/CUSTOMER_SERVICE_SPEC.md).
Status dan temuan audit: [`docs/CUSTOMER_SERVICE_AUDIT.md`](../docs/CUSTOMER_SERVICE_AUDIT.md).

**Bawaan aman:** `CS_OUTBOUND_MODE=off`. Layanan menerima webhook, menyusun draf jawaban, dan menyimpannya,
tetapi TIDAK mengirim apa pun ke pelanggan sampai Founder menyetujui staging.

## Penyiapan cepat

Windows: `powershell -ExecutionPolicy Bypass -File scripts\cs-setup.ps1` (belum diuji di Windows oleh pengembang).
Linux atau macOS (setelah venv dan `pip install`): `python -m customer_service.cli setup`.
Perintah ini membuat folder data, menyalin template knowledge (draft), dan membuat `.env` dengan token admin acak,
outbound `off`, retensi 30 hari, dan secret kosong. Tidak pernah menimpa `.env` atau dokumen yang sudah ada.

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

Supervisor: `pm2 start ecosystem.customer-service.config.js` menjalankan dua proses terpisah dari Agent Hub:
`vanillate-customer-service` dan `vanillate-cs-tunnel` (tunnel Cloudflare `cs-webhook`).
Autostart saat login Windows: `scripts\enable-cs-pm2-login.cmd` (shortcut di folder Startup, sama seperti Agent Hub).
Perintah harian: `pm2.cmd status`, `pm2.cmd logs vanillate-customer-service --lines 30`, `pm2.cmd restart vanillate-customer-service`.
Batas: PM2 memulihkan proses yang mati dan menyala lagi saat login, bukan sebelum login. PC harus menyala dan Ollama berjalan.

## Knowledge base

Semua berkas Markdown di `data/customer-service/knowledge/` langsung dipakai AI, tanpa langkah persetujuan atau
verifikasi. Front matter bersifat opsional (`title`, `source`, `owner`); judul diambil dari heading pertama bila kosong.
Untuk menyimpan catatan atau draf yang tidak boleh dipakai AI, awali nama berkas atau folder dengan `_`
(contoh: `_catatan.md`, `_contoh/`) atau tulis `status: retired`. Indeks ulang otomatis saat start, atau
`python -m customer_service.cli reindex`. Isi dokumen adalah tanggung jawab pemiliknya: tidak ada batas usia dan
tidak ada peringatan dokumen usang.

Paket referensi publik Vanillate.ID dan troubleshooting Discord tersedia di [Knowledge base Vanillate.ID](../knowledge_pack/README.md). Salin hanya bagian yang benar ke folder `knowledge/`; semuanya langsung aktif.

## Operasi

| Tugas | Perintah |
|---|---|
| Daftar percakapan | `python -m customer_service.cli list` |
| Jeda atau lanjutkan AI | `python -m customer_service.cli pause\|resume <customer_id>` |
| Hapus data satu pelanggan | `python -m customer_service.cli delete <customer_id>` |
| Ekspor satu pelanggan | `python -m customer_service.cli export <customer_id>` |
| Backup online (diverifikasi, izin pemilik, dirotasi `CS_BACKUP_KEEP`) | `python -m customer_service.cli backup` |
| Pulihkan backup (layanan harus berhenti) | `python -m customer_service.cli restore <berkas>` |
| Antrean butuh admin | `python -m customer_service.cli attention` |
| Retensi manual | `python -m customer_service.cli purge --days N` |
| Kesehatan | `GET http://127.0.0.1:8090/health/ready` |

API admin (`/admin/*`) memakai `Authorization: Bearer $CS_ADMIN_TOKEN` dan tidak boleh diekspos tunnel.
Middleware tambahan menolak (404) setiap permintaan berheader Cloudflare ke jalur selain `/webhooks/sambungan`.

## Indikator admin (butuh bantuan)

Setiap percakapan yang diserahkan ke admin (permintaan manusia, pembayaran, sumber tidak cukup, keluaran model ditolak,
job gagal, balasan tidak terkirim, atau pesan keluar yang asalnya tidak terbukti) ditandai `needs_attention`
SEBELUM pelanggan diberi tahu. Lihat lewat `python -m customer_service.cli attention`, `GET /admin/attention`,
dan `GET /health/ready` (`attention_waiting`, alarm `attention_waiting` bila lebih dari 15 menit).
Tandai sudah dilihat dengan `cli ack <id>` atau lanjutkan AI dengan `cli resume <id>`.
**Tidak ada notifikasi push**: admin harus membuka salah satu indikator itu. Teks ke pelanggan hanya menyatakan
pertanyaan "dicatat untuk ditinjau admin", tanpa janji waktu.

## Evaluasi retrieval

`python -m customer_service.eval --kb data/customer-service/knowledge --cases kasus.json` (format di `eval.py`).
Dataset uji sintetis ada di `customer_service/tests/eval/`.

## Mengambil payload nyata

Lihat [`docs/CUSTOMER_SERVICE_CAPTURE.md`](../docs/CUSTOMER_SERVICE_CAPTURE.md).

## Rollback

Hentikan proses (`pm2 stop vanillate-customer-service`) lalu nonaktifkan endpoint webhook di dashboard Sambungan.
Tidak ada perubahan pada Agent Hub, VPS, atau nomor WhatsApp yang perlu dibatalkan. Pulihkan DB dengan menyalin
berkas backup ke `data/customer-service/support.sqlite3` saat layanan berhenti.
