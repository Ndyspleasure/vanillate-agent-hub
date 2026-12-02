# Staging baca-saja (outbound OFF)

Tujuan: membuktikan payload nyata, parser, antrean, retrieval, dan draf jawaban **tanpa mengirim apa pun ke pelanggan**.
Syarat tetap: `CS_OUTBOUND_MODE=off`, API key Sambungan **tidak diisi**, tidak ada perubahan nomor, WABA, atau konfigurasi
Sambungan selain endpoint webhook yang disetujui Founder. Semua langkah di komputer Founder; tidak ada deploy.

## Prasyarat (belum dipenuhi, menunggu Founder)
1. Hostname dan tunnel webhook disetujui (`customer_service/cloudflared.example.yml`; hanya `POST /webhooks/sambungan`).
2. `data/customer-service/.env` terisi di komputer: `CS_SAMBUNGAN_WEBHOOK_SECRET`, `CS_ADMIN_TOKEN` (>= 16 karakter),
   `CS_OLLAMA_MODEL` (model yang benar-benar terpasang), `CS_CAPTURE_DIR=data/customer-service/captures`.
3. Knowledge: dokumen di `data/customer-service/knowledge/` langsung aktif (template contoh ada di `_contoh/` dan tidak dipakai).
4. Hanya nomor penguji milik Founder atau tim yang dipakai. Jangan arahkan pelanggan nyata ke staging.

## Urutan
Penyiapan awal: `python -m customer_service.cli setup` (atau `scripts\cs-setup.ps1` di Windows), lalu isi `CS_SAMBUNGAN_WEBHOOK_SECRET` dan `CS_OLLAMA_MODEL` di `.env`.
```sh
python -m customer_service.cli init
python -m customer_service.cli preflight        # semua [FAIL] harus hilang; [WARN] dibaca dan diputuskan
python -m customer_service                       # 127.0.0.1:8090
curl http://127.0.0.1:8090/health/ready          # database true, outbound_mode "off"
```
1. Daftarkan endpoint webhook di dashboard Sambungan (Founder). Kirim pesan dari nomor penguji ke nomor Support.
2. Kumpulkan empat kategori payload sesuai `docs/CUSTOMER_SERVICE_CAPTURE.md`. Untuk kategori yang butuh pengiriman lewat
   API (`message.sent` dari API, `message.failed`), kirimkan HANYA ke nomor penguji dan oleh Founder sendiri, karena
   service ini tidak memiliki API key dan tidak mengirim apa pun.
3. Periksa hasil: job berstatus `skipped` alasan `outbound_disabled` dengan draf tersimpan, tidak ada baris di `outbound`,
   percakapan yang perlu admin muncul di `cli attention`.
4. Jalankan `python -m customer_service.eval --kb data/customer-service/knowledge --cases <kasus nyata>`.
5. Salin payload tersanitasi ke `customer_service/tests/fixtures/real/` dan jalankan `python -m unittest`; empat tes
   kontrak tidak boleh lagi SKIPPED.

## Kriteria lulus staging baca-saja
- Empat payload nyata lulus tes kontrak. Jawab: apakah `message.sent` memuat `sender_type`, dan nilai untuk Business App
  versus API; urutan dan jeda webhook terhadap respons API; nilai `status` nyata (pembaruan `classify_send` bila perlu).
- Tanda tangan sah diterima, tanda tangan salah ditolak, event duplikat tidak membuat job kedua.
- Tidak ada pesan keluar dari service ini (periksa dashboard Sambungan: tidak ada pesan AI terkirim selama uji).
- Draf jawaban benar atau dieskalasikan; tidak ada harga atau URL karangan; pertanyaan di luar knowledge masuk `attention`.
- Restart proses dan restart PC: layanan pulih, antrean tidak hilang. Backup dibuat dan di-restore ke folder lain.

## Hentikan segera bila
Ada pesan keluar dari service, `outbound_mode` bukan `off`, payload mengandung data yang tidak disangka masuk ke log atau
fixture, atau tunnel mengekspos jalur selain webhook. Hentikan proses, nonaktifkan endpoint webhook di Sambungan, laporkan.

## Yang BUKAN bagian staging ini
Mengaktifkan `allowlist` atau `live`, mengisi API key, template WhatsApp, mengubah nomor Coexistence, WABA, atau deploy.
Itu semua memerlukan persetujuan tertulis Founder terpisah.
