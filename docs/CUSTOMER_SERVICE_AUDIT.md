# Customer Service: audit Tahap 0 dan status implementasi

**Tanggal:** 2 Desember 2026. **Spesifikasi:** [CUSTOMER_SERVICE_SPEC.md](CUSTOMER_SERVICE_SPEC.md).
**Cakupan pekerjaan ini:** Tahap 0 sampai 5 selesai di kode dan tes. Tahap 6 (staging, produksi terbatas) **belum dimulai** dan menunggu Founder.
Tidak ada pesan terkirim ke pelanggan, tidak ada onboarding ulang WhatsApp, tidak ada perubahan pada VPS Discord bot, Vercel, atau DNS.

## 1. Temuan audit Tahap 0

Sumber: dokumentasi resmi Sambungan yang dibaca lewat konektor pada 2026-12-02, dan status paket workspace (hanya baca).

| Hal yang diperiksa | Hasil |
|---|---|
| Paket aktif | BASIC, status ACTIVE, berlaku sampai 2027-01-02, perpanjangan otomatis aktif (Rp25.000 per bulan). |
| Akses API dan webhook di BASIC | **Terbukti**: `apiAccess=true`, `webhooksEnabled=true`, batas 3 endpoint webhook, 1 nomor WhatsApp. `aiChatbot=false` (tidak dipakai, AI memang di Ollama). |
| Nomor | Satu nomor WhatsApp terhubung ("Vanillate Studio"). Karena hanya satu, `whatsapp_phone_number_id` opsional, tetapi dapat diisi lewat `CS_WHATSAPP_PHONE_NUMBER_ID`. |
| Signature webhook | `X-Sambungan-Signature` = HMAC-SHA256 hex atas raw body dengan webhook secret. Header lain: `X-Sambungan-Event`, `X-Sambungan-Delivery` (sama dengan `event_id`), `X-Sambungan-Idempotency-Key` (`{message_id}_{event_type}_{menit}`). Diimplementasikan persis. |
| Retry provider | Non-2xx atau timeout: 4 percobaan ulang (1 menit, 5 menit, 30 menit, 2 jam). `event_id` tetap sama. |
| Kirim pesan | `POST /api/v1/public/messages/send`, Bearer. Teks bebas hanya saat jendela 24 jam aktif. Tidak ada kunci idempotensi di sisi kirim, jadi hasil ambigu direkonsiliasi lewat riwayat, tidak pernah dikirim ulang. |
| Riwayat | `GET /messages` (oldest first, cursor, `since`), batas 100 permintaan per menit per workspace. Dipakai untuk rekonsiliasi pesan terlewat dan pengiriman ambigu. |
| `sender_type` | Hanya didokumentasikan pada **Message History**: `customer, ai, auto_reply, agent, broadcast, business_app, business`. Pesan dari API (termasuk balasan kita) tercatat sebagai `business`. |
| Retensi provider | Paket BASIC: `messageRetentionDays = 30`. Kebijakan penghapusan oleh provider belum dibaca; lihat blocker 3. |
| Dukungan `message.sent` dari Business app | Terdokumentasi: event ini juga dikirim untuk pesan dari WhatsApp Business app (ponsel atau WhatsApp Web) pada nomor Coexistence. |

### Perbedaan yang berdampak pada desain (spesifikasi butir 14.9)

Payload **webhook** yang didokumentasikan **tidak memuat `sender_type`**. Akibatnya admin takeover tidak bisa dibuktikan dari webhook saja.
Keputusan implementasi (sesuai aturan "pilih perilaku aman"):

1. `message.sent` yang `message_id`-nya milik balasan AI kita (atau cocok isi pada pengiriman yang masih berjalan) bukan takeover.
2. `sender_type` `business_app` atau `agent` (bila ada, misalnya dari riwayat) = takeover terbukti, mode `human_active`.
3. **Semua keluaran lain yang asalnya tidak terbukti = AI dijeda** (`human_active`, alasan `unverified_outbound`). Konsekuensinya: pesan keluar dari sumber lain (API pihak ketiga, broadcast) juga menjeda AI untuk pelanggan itu sampai admin menekan resume.

Fixture di `customer_service/tests/fixtures/` disusun dari dokumentasi dan **bukan** tangkapan payload nyata (lihat README di folder itu). Bagian integrasi yang bergantung pada bentuk payload nyata ditandai di blocker 1.

## 2. Status per tahap

| Tahap | Status | Bukti |
|---|---|---|
| 0 Audit dan fixture | Selesai sebagian: audit dokumentasi dan paket selesai, fixture sintetis dibuat. Payload nyata belum ada (blocker 1). | Dokumen ini |
| 1 Fondasi lokal | Selesai | `customer_service/` (config, schema SQLite terpisah, FTS5, loader dan chunker, health, template draft), `test_knowledge` |
| 2 Webhook dan antrean | Selesai | HMAC, validasi header dan struktur, idempotensi ganda, commit sebelum ACK, 503 saat DB gagal, batas ukuran, rate limit, `test_webhook` |
| 3 Ollama dan RAG | Selesai (belum dibenchmark di komputer Founder) | Retrieval approved-only, JSON terstruktur, validasi `source_ids`, penjaga klaim (harga dan URL harus ada di sumber), eskalasi deterministik, `test_processor` |
| 4 Outbound Sambungan | Selesai, **terkunci** `CS_OUTBOUND_MODE=off` | Gerbang 24 jam, allowlist, 429 + Retry-After, ambigu tanpa kirim ulang, rekonsiliasi |
| 5 Human handover | Selesai | Deteksi takeover, jeda aman, resume admin teraudit (CLI dan API), serialisasi per pelanggan (job lebih lama digantikan) |
| 6 Staging dan produksi | **Belum dimulai** | Butuh keputusan Founder |

## 3. Peta kriteria penerimaan (spesifikasi bagian 13)

| # | Kriteria | Status |
|---|---|---|
| 1 | Agent Hub tetap lulus | Terbukti: 11 tes lama lulus, `hub/` tidak diubah |
| 2 | Proses, port, DB mandiri | Terbukti: dijalankan sebagai proses sendiri di 127.0.0.1, `support.sqlite3` terpisah |
| 3 | KB hanya approved | Terbukti (tes) |
| 4 | Tidak ada credential atau chat produksi di Git | Terbukti: hanya template draft, `.env.example` kosong, `data/` di `.gitignore` |
| 5 | Signature valid diterima, invalid ditolak | Terbukti (tes) |
| 6 | Duplikat tidak membuat balasan ganda | Terbukti (tes) |
| 7 | Commit sebelum ACK | Terbukti (tes, termasuk 503 saat commit gagal) |
| 8 | Ollama offline tidak memberi jawaban palsu | Terbukti (tes, job tetap queued lalu failed terlihat) |
| 9 | Source ID dari retrieval | Terbukti (tes) |
| 10 | Tanpa sumber = eskalasi | Terbukti (tes) |
| 11 | Balasan admin menghentikan AI | Terbukti di tes dengan fixture sintetis. **Perlu dibuktikan dengan payload nyata** |
| 12 | Resume privat dan terautentikasi | Terbukti (tes CLI dan API dengan token) |
| 13 | Tidak ada teks bebas setelah 24 jam | Terbukti (tes) |
| 14 | 429, timeout, ambigu aman | Terbukti (tes dengan transport tiruan) |
| 15 | Data dapat dihapus sesuai retensi | Mekanisme ada dan teruji (hapus per pelanggan, ekspor, purge). Periode retensi menunggu Founder |
| 16 | Backup dan restore | Backup online + cek integritas teruji. **Uji restore di PC Founder belum dilakukan** |
| 17 | Tunnel tidak mengekspos apa pun selain webhook | Contoh `cloudflared.example.yml` dan penjaga aplikasi (404 untuk lalu lintas Cloudflare ke jalur lain) teruji. **Belum diuji dengan tunnel sungguhan** |
| 18 | Restart PC tanpa perintah manual | **Belum diuji** (butuh Windows Founder) |
| 19 | Tidak ada perubahan VPS Discord bot | Terpenuhi |
| 20 | Laporan ke Founder | Dokumen ini dan ringkasan PR |

## 4. Risiko dan batasan yang diketahui

* **Retrieval masih longgar**: kata umum seperti "bot" bisa mencocokkan dokumen yang tidak relevan. Perlindungan berlapis (model boleh menyatakan `needs_human`, validasi sumber, klaim harga dan URL harus ada di konteks), tetapi kualitas harus dievaluasi dengan knowledge asli sebelum produksi.
* **Jeda AI terlalu agresif oleh desain** saat asal pesan keluar tidak terbukti (lihat bagian 1).
* **Jendela balapan kecil**: admin yang membalas persis saat AI sedang memanggil API kirim bisa menghasilkan dua balasan. Gerbang diperiksa tepat sebelum kirim dan ditandai ulang lewat takeover, tetapi tidak ada kunci terdistribusi.
* **Satu worker, satu proses**: tidak ada antrean multi-instance. Cukup untuk 16 GB RAM dan beban awal.
* **Belum ada benchmark Ollama** (latensi, RAM puncak, kualitas) karena Ollama dan model Founder tidak tersedia di lingkungan ini.
* Dokumen knowledge asli, harga, dan kebijakan **sengaja belum diisi** (tidak ada tebakan).

## 5. Biaya

Tidak ada biaya baru: Python, SQLite, Ollama lokal, Cloudflare Tunnel. Sambungan BASIC sudah berjalan (Rp25.000 per bulan). Tidak ada pembelian atau perubahan paket.

## 6. Blocker dan keputusan Founder

1. **Payload nyata.** Tangkap dari dashboard Sambungan (Developers, Webhooks, uji kirim atau log) payload `message.received`, `message.sent` (dari WhatsApp Business app **dan** dari API) serta `message.failed`, sanitasi nomor dan isi, lalu simpan sebagai fixture. Terutama: apakah webhook `message.sent` membawa penanda asal (mis. `sender_type`). Tanpa ini, perilaku "jeda bila tidak terbukti" tetap aman tetapi mungkin terlalu sering menjeda.
2. **Secret dan model.** Isi `data/customer-service/.env` di komputer (webhook secret, API key, `CS_ADMIN_TOKEN`, `CS_OLLAMA_MODEL` sesuai model yang terpasang). Secret tidak pernah dikirim lewat chat atau Git.
3. **Retensi dan penghapusan di Sambungan.** Konfirmasi masa retensi dan prosedur penghapusan di sisi provider (paket menunjukkan 30 hari) dan setujui periode retensi lokal (usulan 30 hari) sebelum `CS_RETENTION_DAYS` diisi.
4. **Isi knowledge.** Verifikasi dan setujui dokumen (harga, paket, kebijakan, kontak) sebelum `status: approved`.
5. **Rute tunnel.** Setujui hostname webhook publik dan pembuatan tunnel (belum dibuat; tidak mengubah DNS dari sesi ini).
6. **Staging.** Setujui daftar nomor penguji (`CS_ALLOWLIST`) dan mulai Tahap 6. Peralihan `CS_OUTBOUND_MODE` dari `off` ke `allowlist` lalu `live` hanya atas persetujuan Founder.
7. **Template di luar jendela 24 jam** tetap di luar MVP kecuali Founder meminta fase berikutnya.
