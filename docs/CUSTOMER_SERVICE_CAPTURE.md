# Prosedur mengambil payload nyata dari Sambungan

Tujuan: mengganti fixture sintetis dengan payload **nyata tersanitasi** agar parser dan deteksi handover terbukti
terhadap nomor Coexistence yang sebenarnya. Fixture sintetis (`customer_service/tests/fixtures/synthetic/`) hanya
disusun dari dokumentasi dan **bukan** bukti integrasi produksi. Sampai keempat berkas nyata ada,
`test_real_payloads` (kelas `RealPayloadContract` di `test_ops.py`) tampil **SKIPPED**, bukan lulus.

Aturan: hanya gunakan **nomor penguji milik Founder atau tim**, bukan pelanggan nyata. Prosedur ini mengirim
pesan dari dan ke nomor penguji; setiap langkah kirim dilakukan Founder sendiri. Jangan commit payload mentah.

## Prasyarat (keputusan Founder)

1. Endpoint webhook di dashboard Sambungan (Developers, Webhooks) mengarah ke tunnel yang menuju
   `POST /webhooks/sambungan` saja (`customer_service/cloudflared.example.yml`). Paket BASIC mengizinkan 3 endpoint.
2. `data/customer-service/.env` berisi `CS_SAMBUNGAN_WEBHOOK_SECRET`, dan `CS_OUTBOUND_MODE=off`.
3. Tambahkan `CS_CAPTURE_DIR=data/customer-service/captures`.

## Langkah

Jalankan `python -m customer_service`. Dengan `CS_CAPTURE_DIR`, setiap webhook **yang tanda tangannya sah** disimpan
sebagai bentuk tersanitasi (nomor, nama, isi, URL media, dan ID diganti pseudonim; tanda tangan dan cookie dibuang).
Payload mentah tidak pernah ditulis ke disk. Batas 50 berkas.

| Kategori | Cara memicu dari nomor penguji | Berkas tujuan |
|---|---|---|
| `message.received` | Kirim pesan teks dari ponsel penguji ke nomor Support | `message_received.json` |
| `message.sent` dari WhatsApp Business App | Balas pesan itu dari WhatsApp Business Android atau WhatsApp Web | `message_sent_business_app.json` |
| `message.sent` dari API | Kirim satu pesan ke nomor penguji lewat Public API dari terminal Founder (kunci API tidak pernah masuk berkas ini) | `message_sent_api.json` |
| `message.failed` | Picu kegagalan terkontrol ke nomor penguji, misalnya teks bebas di luar jendela 24 jam, lalu catat event gagalnya | `message_failed.json` |

Untuk menangkap `message.failed` Founder yang memutuskan cara memicunya. Jangan memicu kegagalan ke pelanggan nyata.

## Sanitasi manual (bila memakai salinan dari dashboard)

```sh
python -m customer_service.sanitize masuk.json keluar.json
```

Perintah ini menolak menulis hasil bila ada nilai asli (string 6 karakter atau lebih) yang masih muncul.
Hasil `CS_CAPTURE_DIR` sudah berformat benar. Salin berkas yang dipilih ke
`customer_service/tests/fixtures/real/` dengan nama pada tabel di atas.

## Yang harus dicocokkan lalu dicatat di CUSTOMER_SERVICE_AUDIT.md

- Apakah payload `message.sent` memuat `sender_type` (dan nilainya untuk Business App versus API).
- Nama dan tipe setiap field di `data`, format `message_id`, format `timestamp`, dan `content` pada media.
- Header: apakah `X-Sambungan-Event` dan `X-Sambungan-Delivery` selalu ada dan cocok dengan payload.
- Apakah pesan dari API juga memicu `message.sent` dan seberapa cepat dibanding respons API (urutan balapan).
- Apakah balasan dari Business App muncul di webhook dan di Message History dengan `sender_type` yang sama.

## Setelah berkas ada

```sh
python -m unittest customer_service.tests.test_ops -v   # RealPayloadContract tidak lagi SKIPPED
```

Jika payload nyata berbeda dari asumsi (misalnya `sender_type` ada di webhook), **jangan menebak**: hentikan bagian
yang terdampak, perbarui parser dan spesifikasi, dan laporkan buktinya. Hapus `CS_CAPTURE_DIR` setelah selesai.
