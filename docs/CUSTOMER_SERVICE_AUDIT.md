# Customer Service: audit Tahap 0 dan status implementasi

**Tanggal:** 2 Desember 2026. **Spesifikasi:** [CUSTOMER_SERVICE_SPEC.md](CUSTOMER_SERVICE_SPEC.md).
**Cakupan:** Tahap 0 sampai 5 selesai di kode dan tes, lalu diaudit ulang dan diperkuat (bagian 5). Tahap 6 (staging, produksi terbatas) **belum dimulai** dan menunggu Founder.
**Status teknis:** layak ditinjau dan siap masuk uji staging terbatas. **Belum** layak produksi (lihat bagian 6 dan 7; persiapan uji: [CUSTOMER_SERVICE_STAGING.md](CUSTOMER_SERVICE_STAGING.md)).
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

Fixture di `customer_service/tests/fixtures/synthetic/` disusun dari dokumentasi dan **bukan** bukti integrasi produksi. Payload nyata tersanitasi akan masuk ke `fixtures/real/` lewat prosedur [CUSTOMER_SERVICE_CAPTURE.md](CUSTOMER_SERVICE_CAPTURE.md); sampai ada, empat tes kontraknya tampil SKIPPED.

## 2. Status per tahap

| Tahap | Status | Bukti |
|---|---|---|
| 0 Audit dan fixture | Audit dokumentasi dan paket selesai. Prosedur dan alat capture siap (`CS_CAPTURE_DIR`, `sanitize`). **Payload nyata belum diambil** (blocker 1). | Dokumen ini, `CUSTOMER_SERVICE_CAPTURE.md` |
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
| 11 | Balasan admin menghentikan AI | Terbukti di tes (termasuk balapan dan teks identik) dengan fixture sintetis. **Perlu dibuktikan dengan payload nyata** |
| 12 | Resume privat dan terautentikasi | Terbukti (tes CLI dan API dengan token) |
| 13 | Tidak ada teks bebas setelah 24 jam | Terbukti (tes) |
| 14 | 429, timeout, ambigu aman | Terbukti (tes dengan transport tiruan) |
| 15 | Data dapat dihapus sesuai retensi | Mekanisme ada dan teruji (hapus per pelanggan, ekspor, purge). Periode retensi menunggu Founder |
| 16 | Backup dan restore | Backup online, verifikasi, izin pemilik, rotasi, dan restore ke lokasi baru (FTS utuh) teruji. **Uji restore di PC Founder belum dilakukan** |
| 17 | Tunnel tidak mengekspos apa pun selain webhook | Contoh `cloudflared.example.yml` dan penjaga aplikasi (404 untuk lalu lintas Cloudflare ke jalur lain) teruji. **Belum diuji dengan tunnel sungguhan** |
| 18 | Restart PC tanpa perintah manual | **Belum diuji** (butuh Windows Founder) |
| 19 | Tidak ada perubahan VPS Discord bot | Terpenuhi |
| 20 | Laporan ke Founder | Dokumen ini dan ringkasan PR |

## 4. Biaya

Tidak ada biaya baru: Python, SQLite, Ollama lokal, Cloudflare Tunnel, GitHub Actions (repo ini). Sambungan BASIC sudah berjalan (Rp25.000 per bulan). Tidak ada pembelian atau perubahan paket.

## 5. Audit ulang dan penyempurnaan (iterasi kedua)

### 5.1 CI GitHub
`.github/workflows/ci.yml` (baru; sebelumnya repo tidak punya workflow, jadi tidak ada workflow lain yang diubah dan proyek Vercel tidak disentuh). Pada `pull_request` dan `push` ke `main`: Python 3.12, pasang dependensi Agent Hub dan Customer Service, cek FTS5, `ruff check`, `ruff format --check`, lalu `python -m unittest -v` yang menjalankan tes Agent Hub lama dan Customer Service sekaligus.

### 5.2 Handover: audit pemakaian content hash
**Temuan:** versi awal menganggap pesan keluar sebagai milik AI bila isinya sama dengan pengiriman yang sedang berlangsung. Itu salah: admin yang mengirim teks identik akan dianggap AI, sehingga takeover terlewat.
**Perbaikan:**
- Bukti kepemilikan hanya `message_id` yang dikembalikan API kita. Isi pesan **tidak pernah** cukup.
- Webhook yang tiba saat pengiriman AI berlangsung dan idnya belum dikenal masuk `pending_outbound`, bukan diputuskan dari isi. Setelah respons API: id yang cocok dilepas sebagai milik AI, **sisanya terbukti bukan milik kita** sehingga AI dijeda (`admin_during_send`) dan percakapan ditandai.
- Pengiriman ambigu hanya diselesaikan bila Message History menunjukkan `sender_type=business` (asal API), isi cocok sebagai penyaring kandidat, dan id belum dipakai. Pesan `business_app` atau `agent` berisi sama **tidak** dianggap balasan AI dan menjadi takeover.
- Selama ada pengiriman yang hasilnya belum pasti, AI tidak membalas lagi untuk pelanggan itu (`pending_reconciliation`).
- Proses mati setelah memanggil API: baris `sending` yang tertinggal diubah menjadi ambigu, tidak dikirim ulang, direkonsiliasi, dan bila tidak terbukti terkirim admin ditandai `reply_not_delivered`.
- Tes: pesan manual berisi identik, admin mengirim saat AI mengirim (berhasil, dibatasi laju, dengan teks identik), webhook sebelum respons API, balasan admin sebelum gerbang, crash sesudah API call, `sender_type` hilang.

### 5.3 Indikator admin dan janji eskalasi
**Temuan:** versi awal memberi tahu pelanggan "diteruskan ke admin" dan menjeda AI, tetapi tidak ada apa pun yang memberi tahu admin. Itu janji eskalasi yang tidak terjadi.
**Perbaikan:** percakapan ditandai `needs_attention` (alasan dan waktu) **sebelum** pelanggan diberi teks, juga saat outbound mati. Terlihat di `cli attention`, `GET /admin/attention`, dan `/health/ready` (jumlah, alarm `attention_waiting` setelah 15 menit, `ambiguous_outbound`). Teks ke pelanggan diubah menjadi "dicatat untuk ditinjau admin" tanpa janji waktu. **Tidak ada notifikasi push:** admin harus melihat indikator itu, dan ini dicatat sebagai risiko (bagian 6).

### 5.4 Knowledge dan RAG
FTS5 tetap, tanpa vector database atau API embedding. Peningkatan: pengakar kata ringan yang diindeks di FTS5 ("pembayaran" cocok dengan "bayar"), sinonim kecil, bobot rendah untuk kata umum ("bot"), dan saringan cakupan istilah sehingga dokumen yang hanya cocok pada satu kata umum tidak dikembalikan. Dokumen yang `last_verified_at` melebihi `CS_KNOWLEDGE_MAX_AGE_DAYS` (90) tidak dipakai menjawab dan dilaporkan di `/health/ready`. Tanggal verifikasi dokumen approved divalidasi (YYYY-MM-DD). Isi dokumen dibersihkan dari tag pembatas prompt.
**Dataset evaluasi** (`tests/eval/`, 27 kasus sintetis: produk, harga, FAQ, troubleshooting, tidak relevan, injection, draft) dan `python -m customer_service.eval` yang juga bisa dijalankan terhadap knowledge asli: hasil 27/27, tanpa dokumen usang atau draft yang bocor. Sebelum iterasi ini dua kasus gagal (kata berimbuhan), dan perbaikannya diverifikasi oleh dataset yang sama. Uji tambahan: harga dan URL karangan, model menolak (`needs_human`), pertanyaan tidak relevan tidak memanggil model, hanya dokumen usang menyebabkan eskalasi, injection di pesan dan di dokumen knowledge, kata sandi/OTP diminta model ditolak. Template tetap `draft` (tes menjaga ini, dan tidak ada dokumen approved ber-front matter di repo di luar data uji).

### 5.5 Keamanan dan operasional
- **Pembatas laju:** sebelumnya banjir tanda tangan palsu dapat menghabiskan kuota dan menolak event sah. Kini tanda tangan diverifikasi dulu; kegagalan punya pembatas sendiri (30 per menit, lalu 429), event sah tidak terpengaruh (tes membanjiri 200 tanda tangan palsu).
- **Validasi konfigurasi saat start:** retensi harus bilangan bulat >= 1, token admin >= 16 karakter, host harus loopback, data dir tidak boleh folder `state` Agent Hub, mode `allowlist` butuh daftar nomor, mode selain `off` butuh secret, mode `live` menolak start tanpa `CS_LIVE_APPROVAL`. Secret tidak muncul di `repr` atau log (tes memeriksa log).
- **Retensi:** `purge_expired` menolak nilai tidak sah, tidak menghapus percakapan yang masih punya pengiriman ambigu, dan ikut membersihkan audit lama. `delete_customer` kini juga melepas ID pelanggan dari `audit_log` (sebelumnya tertinggal).
- **Backup:** diverifikasi `integrity_check`, izin pemilik saja (POSIX; di Windows lewat ACL folder), dirotasi (`CS_BACKUP_KEEP`), dan perintah `restore` memeriksa integritas dan versi skema serta menyimpan cadangan pengaman sebelum menimpa. Catatan: backup lama tetap memuat data yang sudah dihapus per pelanggan sampai terotasi.
- **Pemisahan DB:** tes memastikan paket tidak mengimpor `hub`, tidak merujuk `hub.sqlite3`, dan data dir tidak boleh menunjuk ke state Agent Hub. `hub/` tidak diubah.
- **Secret:** tes memindai pola kunci di repo; `.env.example` hanya berisi nilai kosong atau `off`; `data/`, `.env`, `*.sqlite3`, `backups/` di `.gitignore`.
- **Idempotensi outbound:** satu baris `outbound` per job (UNIQUE) dibuat sebelum API dipanggil; 429 menghapus baris itu (tidak ada pesan terkirim) lalu mencoba lagi; ambigu tidak pernah dikirim ulang.
- Nomor Coexistence dan konfigurasi Sambungan tidak diubah. Outbound tetap `off`.

### 5.6 Koreksi terakhir sebelum staging
- **Status pengiriman.** Worker kini memeriksa `SendResult.status`. Hanya `sent`, `delivered`, `read` dicatat `sent`. `failed` (dan sejenisnya) dicatat gagal. Status lain atau kosong **tidak** dianggap terkirim: pengiriman ditandai ambigu dengan `message_id` yang diketahui, AI tidak membalas lagi untuk pelanggan itu, dan rekonsiliasi memutuskan lewat id di Message History (status FAILED menjadi gagal dan admin ditandai). `message.failed` yang tiba **sebelum** respons API disimpan di `failed_messages` dan dicocokkan saat respons tercatat, sehingga tidak tertimpa menjadi `sent`. Yang tiba **sesudah** respons mengoreksi job dan outbound menjadi gagal dan menandai admin. Event `delivered`, `read`, atau `sent` yang terlambat tidak lagi menimpa status gagal.
- **Penghapusan data.** `webhook_events` kini punya `customer_id` (NOT NULL, berindeks). `delete_customer()` menghapus semua event pelanggan, termasuk yang diabaikan (channel lain), event gagal, dan event tanpa pesan terkait, serta `failed_messages`; event pelanggan lain tidak tersentuh. Skema awal (versi 1) diubah di tempat karena belum ada database produksi; database apa pun yang dibuat dari commit sebelumnya harus dibuang dan dibuat ulang (tidak ada migrasi data lama).
- **Sanitizer.** Nilai enum (`event_type`, `channel`, `direction`, `message_type`, `sender_type`, `status`) hanya dipertahankan bila ada di allowlist; nilai lain menjadi `<enum-tidak-dikenal>` dan kuncinya dilaporkan di `redacted_enum_keys` serta oleh CLI (PERIKSA). Nama kunci non-snake_case (mis. nomor sebagai kunci) diganti, header selain `x-sambungan-event` dan `content-type` yang dikenal disamarkan, dan `assert_clean` kini menandai nilai atau kunci asli yang masih tersisa.
- Setiap koreksi diuji, dan tiap tes diverifikasi dengan merusak kodenya sementara (5 mutasi, semuanya terdeteksi).

### 5.7 Dua koreksi terakhir (kontrak SendResult dan sanitizer)
- **SendResult.** Klien tidak lagi memberi nilai bawaan `"sent"`: status yang tidak ada, null, kosong, atau bukan string disimpan apa adanya (None). Pada respons awal `POST /messages/send` **hanya `sent`** yang langsung dianggap berhasil; `delivered` dan `read` tidak dianggap bukti pada respons awal (tidak ada kontrak yang menjaminnya). Status kosong atau tidak dikenal menjadi tidak terkonfirmasi, outbound ditandai ambigu dengan `message_id`, AI berhenti membalas pelanggan itu, dan rekonsiliasi memutuskan. Pada Message History, `sent`, `delivered`, atau `read` hanya menyelesaikan pengiriman bila **message ID cocok** (atau, pada jalur tanpa id, asal `business`, isi cocok, dan status terbukti); `failed` menjadikan gagal dan admin ditandai. `message.failed` yang tiba lebih dulu daripada respons awal (juga pada respons tidak terkonfirmasi) atau lebih dulu daripada rekonsiliasi tidak pernah berubah menjadi berhasil, dan event `delivered`, `read`, `sent` yang terlambat atau tidak berurutan tidak menimpanya.
- **Sanitizer.** Validasi nama kunci snake_case generik diganti **allowlist nama field** yang dikenal dari dokumentasi Sambungan. Nama lain (termasuk snake_case seperti `budi_santoso`, nomor, atau email sebagai kunci, di objek maupun array bersarang) dipseudonimkan. Nama header yang tidak dikenal dipseudonimkan (`x-redacted-...`) dan nilai semua header disamarkan kecuali event dan content-type yang sah. `assert_clean()` memeriksa nilai, **nama kunci asli**, dan **seluruh header** (nama dan nilai); pengambil payload di webhook membatalkan penulisan bila hasilnya tidak bersih. Struktur (kedalaman, jumlah elemen) dan field penting tetap sehingga hasilnya dapat di-parse. Nama field tak dikenal dilaporkan (`pseudonymized_key_count`); `--allow-key` hanya menerima nama huruf kecil/angka/garis bawah dan dipakai setelah Founder memeriksa namanya.
- **Mutation check:** 11 mutasi (nilai bawaan status, delivered/read pada respons awal, status history tidak diperiksa di kedua jalur, kunci generik, header tidak dipseudonimkan, `assert_clean` mengabaikan kunci/nama header/nilai header, `message.failed` dini diabaikan) semuanya terdeteksi tes.
- **Persiapan staging baca-saja:** `docs/CUSTOMER_SERVICE_STAGING.md` dan `python -m customer_service.cli preflight` (menolak lanjut bila outbound tidak OFF, secret hilang, atau knowledge bermasalah).

### 5.8 Temuan staging pertama: payload nyata tidak cocok dengan parser
Pada staging baca-saja (2026-12-02) Sambungan mengirim `message.received`, `message.sent`, dan `message.delivered` dari nomor Support. Layanan menerima dan memverifikasi tanda tangan, tetapi menjawab 202 karena parser menolak bentuknya (tanda tangan sah, bentuk tidak dikenal). Artinya asumsi dari dokumentasi belum cocok dengan payload nyata, sesuai peringatan di bagian 1 dan 6. Tidak ada pesan terkirim ke pelanggan dan tidak ada pesan, job, atau percakapan yang tersimpan dari event itu.
Perbaikan alat diagnosis: penolakan parser kini dicatat di log dengan **nama pemeriksaan yang gagal** (mis. `timestamp`, `message_id`, `header event tidak cocok`; tidak pernah nilai dari pelanggan), dan, bila `CS_CAPTURE_DIR` aktif, bentuk payload TERSANITASI ikut disimpan dengan penanda `parse_error`. Parser belum diubah: bentuk nyata harus dilihat dulu, tidak ditebak.

### 5.9 Temuan staging kedua: payload cocok dokumentasi, hanya header delivery yang berbeda
Tangkapan tersanitasi dari `message.received` nyata (2026-12-02) menunjukkan bentuk payload **sama dengan dokumentasi**: `event_type`, `event_id`, `timestamp` ISO, dan `data` berisi `message_id`, `customer_id`, `customer_phone`, `whatsapp_user_id`, `whatsapp_username`, `direction`, `message_type`, `content`, `channel`. Satu-satunya penolakan: `header delivery tidak cocok` (header `X-Sambungan-Delivery` tidak sama dengan `event_id`, atau tidak ada).
- **Cacat diagnosis di sanitizer (diperbaiki):** sanitizer mengarang header `x-sambungan-delivery` dari `event_id`, sehingga tangkapan tidak bisa membedakan header hilang dari header berbeda. Kini header dicatat apa adanya lewat penanda `delivery_header` (`absent`, `match`, `differs`) dan tidak pernah dikarang. Nama header `x-sambungan-...` yang belum terdaftar tetap dipseudonimkan (aturan prefix sempat diusulkan lalu dicabut setelah temuan review: nama seperti `X-Sambungan-Customer-6281...` akan membawa nomor telepon). Founder dapat mendaftarkan nama yang sudah diperiksa, hanya berhuruf (tanpa angka, titik, atau @), lewat `CS_CAPTURE_ALLOW_HEADERS` atau `--allow-header`; nama aman yang belum terdaftar dicatat di log lokal PC agar dapat dipilih.
- **Perubahan parser (keputusan, bukan tebakan murni):** header delivery tidak lagi menolak event. Keaslian dijaga tanda tangan HMAC atas isi, dan dedup memakai `event_id` di payload, jadi header itu hanya informasi. Perbedaan atau ketiadaannya dicatat di log dan dihitung (`delivery_header_anomalies`). Header event (`X-Sambungan-Event`) tetap wajib cocok dengan `event_type`, dan `event_id` kosong tetap ditolak.
- **Belum diketahui:** apakah header delivery hilang atau hanya berbeda nilai dari `event_id`. Tangkapan berikutnya (kini dengan penanda `delivery_header`) menjawabnya. Dokumentasi Sambungan menyatakan keduanya sama; kenyataan menunjukkan tidak, sehingga dokumentasi tidak boleh dijadikan satu-satunya sumber.

### 5.10 Staging ketiga: fixture nyata pertama dan latensi AI

- Fixture nyata tersanitasi pertama: `tests/fixtures/real/message_received.json`. Bentuknya sesuai dokumentasi; header `X-Sambungan-Delivery` ada tetapi nilainya berbeda dari `event_id` (diterima, dicatat sebagai `differs`).
- Pipeline ujung ke ujung berjalan dengan outbound off: draf tersusun dan disimpan (`skipped/outbound_disabled`). Perintah `cli drafts` menampilkannya secara lokal.
- Latensi: permintaan pertama setelah model menganggur melewati batas lama 120 detik (model dimuat ke memori), permintaan berikutnya 34,7 detik. Keputusan Founder: pesan masuk jarang, maka AI diberi waktu panjang. `CS_OLLAMA_TIMEOUT` bawaan 600 detik, `CS_OLLAMA_KEEP_ALIVE` 30 menit, lease job 720 detik (harus lebih besar dari timeout agar job lambat tidak diambil ulang).
- Belum ada payload nyata untuk `message.sent` (Business App dan API) dan `message.failed`; asumsi handover tetap belum terbukti.

### 5.11 Staging keempat: pertanyaan sehari-hari tidak ditemukan

- Pertanyaan nyata "berapa lama kalo narik VP?" tidak memanggil AI (draf eskalasi bawaan), padahal dokumen wallet memuat jawabannya. Penyebab: "narik" tidak dikenali sebagai "tarik", ditambah kata penyerta ("berapa", "kalo") menurunkan cakupan istilah.
- Perbaikan: kamus bahasa percakapan (`COLLOQUIAL`), sinonim penarikan/pencairan, kata penyerta tambahan sebagai stop word. Kata dua huruf (mis. "wd") tetap diabaikan. Diuji pada dokumen wallet asli yang disetujui dan dengan tes baru.
- Pelajaran: kegagalan pencarian terlihat sebagai eskalasi, bukan error. Pantau lewat `cli drafts` (`llm_ms=-`) dan perluas kamus dari pertanyaan nyata.
- Latensi nyata: 87,6 detik pada permintaan dingin tanpa timeout (batas baru 600 detik).

### 5.12 Label AI pada setiap pesan otomatis

- Setiap pesan otomatis layanan (jawaban, sapaan, teks pengalihan ke admin) diakhiri `_Jawaban ini dibuat oleh AI, dapat menyebabkan kesalahan._` (`CS_AI_DISCLAIMER`, tidak bisa dikosongkan). Pesan admin manusia tidak diberi label.
- Hash isi pesan untuk rekonsiliasi dan handover dihitung dari teks LENGKAP yang terkirim. Pesan admin yang kebetulan sama dengan jawaban AI tanpa label tidak lagi dikira pesan AI. Riwayat untuk model dibersihkan dari label agar tidak disalin ke jawaban.
- Belum diuji dengan WhatsApp nyata: format miring `_..._` dan panjang pesan perlu dilihat di ponsel saat uji allowlist.

### 5.13 Konteks percakapan

- AI membaca `CS_HISTORY_MESSAGES` pesan terakhir (bawaan 6: pesan terbaru + 5 sebelumnya, termasuk balasan AI dan admin, 2 sampai 21).
- Pertanyaan lanjutan tanpa kata kunci sendiri mencari sumber bersama pertanyaan pelanggan tepat sebelumnya. Pertanyaan tak terkait ("cuaca besok") tidak meminjam konteks lama dan tetap dialihkan ke admin.
- Batas: hanya satu pertanyaan sebelumnya yang dipinjam untuk pencarian; riwayat lebih jauh hanya dibaca model, tidak dipakai mencari sumber. Belum diuji pada percakapan nyata.

### 5.14 Kembali ke AI otomatis dan pertanyaan klarifikasi

- **`CS_HUMAN_IDLE_RESUME_HOURS` (bawaan 2, 0 = mati).** Saat pelanggan menulis dan admin sudah diam selama N jam sejak pesan terakhirnya, percakapan kembali ke AI (`idle_resume`, tercatat di audit). Dicek malas saat pesan masuk, tanpa timer dan tanpa polling. Yang dilepas: `admin:*` dan `unverified*`. Jeda manual (`paused`) tidak pernah dilepas otomatis. Pesan AI sendiri tidak dihitung sebagai aktivitas admin.
- **Mengapa `unverified*` ikut dilepas:** fixture `message.sent` tidak memuat `sender_type`. Bila payload Business App asli juga begitu (belum terbukti), balasan admin selalu tercatat `unverified_outbound`, dan tanpa ini fitur tidak akan pernah jalan.
- **`CS_MAX_CLARIFICATIONS` (bawaan 2, 0 = langsung alihkan).** Bila tidak ada sumber yang cocok, AI bertanya balik lebih dulu dengan teks tetap (1: minta penjelasan, 2: minta teks yang muncul), lalu dialihkan ke admin. Model juga boleh bertanya sendiri lewat `clarify=true` (tanpa tautan, harga, atau permintaan data sensitif; maks 300 karakter, harus berupa pertanyaan). Hitungan berurutan, direset oleh jawaban. Penanda `[klarifikasi]` hanya di catatan draf lokal, tidak dikirim ke pelanggan.
- **Belum terbukti:** pertanyaan klarifikasi dari model 3B (jalur `clarify`) hanya diuji dengan model tiruan. Pertanyaan di luar topik (mis. cuaca) juga mendapat klarifikasi dua kali sebelum dialihkan.

### 5.15 Sistem draft dan verifikasi knowledge dihapus

- Keputusan Founder: knowledge ditulis sendiri oleh Founder, jadi setiap dokumen di `data/customer-service/knowledge/` langsung aktif. `status` (draft/approved), kewajiban `last_verified_at`, batas usia dokumen (`CS_KNOWLEDGE_MAX_AGE_DAYS`), alarm `stale_knowledge`, dan atribut `diverifikasi` pada konteks AI dihapus. Front matter opsional.
- Satu-satunya cara agar berkas tidak dipakai AI: nama berkas atau folder berawalan `_`, atau `status: retired`. `cli setup` menyalin 8 template berisi teks isian ke `knowledge/_contoh/` agar placeholder tidak pernah aktif tanpa sengaja.
- **Risiko yang diterima:** dokumen yang salah atau usang (harga, jadwal, kebijakan) langsung dijawab ke pelanggan tanpa peringatan. Pagar yang tersisa: AI hanya boleh menjawab dari konteks, tautan dan harga di jawaban harus ada di sumber, dan tidak ada sumber berarti klarifikasi lalu admin.
- Berkas lama berstatus `draft` di folder knowledge sekarang ikut aktif. Periksa dengan `findstr /s /m /c:"status: draft" data\customer-service\knowledge\*.md` sebelum memperbarui layanan.

### 5.16 Temuan uji nyata: satu pengalihan mengunci AI selamanya

- Uji `allowlist` pertama (tangkapan layar WhatsApp Founder): setelah satu balasan "dicatat untuk ditinjau admin", tiga pertanyaan berikutnya (yang seharusnya terjawab) tidak dibalas sama sekali. Penyebab: setiap pengalihan mengubah percakapan ke `paused`, dan hanya `cli resume` yang membukanya. Ini bertentangan dengan keputusan produk "AI menjawab dulu sebisanya, handover baru berjalan saat admin membalas".
- Perbaikan: **pengalihan lunak** (`needs_human:no_source`, `:unclear`, `:bad_output`) hanya menyalakan tanda perhatian untuk admin, mode tetap `ai`. **Pengalihan keras** (pelanggan minta manusia, atau model menilai soal pembayaran/keamanan) tetap menahan AI, tetapi kini ikut dilepas oleh `CS_HUMAN_IDLE_RESUME_HOURS`; tanda perhatian tetap ada sehingga permintaan manusia tidak hilang. Jeda manual (`admin_pause`) tetap tidak pernah dilepas otomatis.
- Bukti kode tertinggal: balasan pengalihan pada tangkapan layar tidak berlabel AI, artinya layanan di PC berjalan dengan versi sebelum label AI (PR #9).
- Pelajaran: kegagalan seperti ini hanya terlihat pada percakapan berurutan dengan pengiriman nyata; tes satu pesan tidak menangkapnya. Tes regresi kini mengirim dua pertanyaan berurutan.

## 6. Risiko yang belum selesai

1. **Integrasi belum terbukti pada payload nyata.** Seluruh bukti handover memakai fixture sintetis. Jika webhook nyata tidak memuat `sender_type` (sesuai dokumentasi), semua pesan keluar non-AI menjeda AI, yang aman tetapi bisa menjeda terlalu sering (mis. pesan lewat API pihak lain, broadcast).
2. **Tidak ada notifikasi push untuk admin.** Indikator hanya terlihat bila admin membuka CLI, endpoint admin, atau memeriksa kesehatan. Tanpa pemantauan, pelanggan bisa menunggu lama. Saluran notifikasi (mis. WhatsApp ke admin, Discord, toast Windows) butuh keputusan Founder.
3. **Jendela balapan kecil tersisa:** admin yang mengirim setelah gerbang terakhir dicek tetapi sebelum API menerima pesan AI bisa menghasilkan dua balasan. Dideteksi sesudahnya (AI dijeda dan ditandai), tetapi tidak dapat dicegah tanpa kunci di sisi Sambungan.
4. **Pengiriman ambigu bergantung pada `sender_type=business` di Message History.** Bila nilainya berbeda pada akun nyata, pengiriman ambigu tidak pernah terselesaikan otomatis dan berakhir `reply_not_delivered` bagi admin (aman, tetapi manual).
5. **Kualitas retrieval belum teruji pada knowledge asli.** 27/27 berlaku pada dataset sintetis kecil yang saya susun sendiri (risiko menyesuaikan diri dengan data uji). Pengakar kata dan sinonim bersifat heuristik berbahasa Indonesia. Wajib dievaluasi ulang dengan pertanyaan pelanggan nyata (dengan persetujuan) sebelum produksi.
6. **Kualitas jawaban model belum diukur:** belum ada benchmark Ollama (latensi, RAM, kualitas) di komputer Founder. Penjaga struktur dan klaim ada, tetapi jawaban benar secara semantik tidak dapat dijamin oleh validator.
7. **Belum diuji di Windows Founder:** restart PC, autostart PM2, tunnel sungguhan, restore backup, ACL berkas. Izin berkas 0600 hanya berlaku di POSIX.
8. **Retensi:** periode lokal belum disetujui (otomatis mati). Kebijakan penghapusan di Sambungan belum diverifikasi (paket menunjukkan 30 hari).
9. **Skema database tahap awal (versi 1) diubah di tempat** selama iterasi ini (terakhir menambah `webhook_events.customer_id` dan `failed_messages`) karena belum ada database produksi. Setelah dipakai, perubahan berikutnya wajib lewat migrasi.
12. **Kontrak status API belum diverifikasi pada respons nyata.** Hanya `sent` yang terdokumentasi pada respons awal; kode memperlakukan selain itu sebagai tidak terkonfirmasi (aman). Nilai status gagal (`failed`, `error`, `rejected`, `undelivered`) dan nilai status pada Message History (`SENT`, `DELIVERED`, `READ`, `FAILED`) adalah asumsi sampai dibandingkan dengan respons nyata.
13. **Allowlist enum dan nama field sanitizer** disusun dari dokumentasi. Nilai atau nama field nyata yang sah tetapi belum terdaftar akan disamarkan dan dilaporkan (aman, tetapi fixture kurang informatif sampai allowlist diperluas lewat tinjauan manual).
10. Template untuk pesan di luar jendela 24 jam tetap di luar MVP.
11. Satu proses dan satu worker; tidak ada failover.

## 7. Keputusan dan tindakan Founder

1. **Ambil payload nyata** mengikuti [CUSTOMER_SERVICE_CAPTURE.md](CUSTOMER_SERVICE_CAPTURE.md) dan laporkan apakah `message.sent` memuat penanda pengirim.
2. Isi `data/customer-service/.env` di PC (webhook secret, API key, token admin >= 16 karakter, nama model Ollama yang terpasang). Secret tidak lewat chat atau Git.
3. Setujui hostname webhook dan pembuatan tunnel (belum dibuat; DNS tidak diubah).
4. Putuskan saluran notifikasi admin (risiko 2).
5. Verifikasi dan setujui knowledge (harga, paket, kebijakan, kontak); template tetap draft sampai itu.
6. Setujui periode retensi lokal dan konfirmasi kebijakan hapus di Sambungan.
7. Setujui nomor penguji untuk Tahap 6. `CS_OUTBOUND_MODE` tetap `off` sampai persetujuan tertulis Founder; mode `live` tambahan menolak start tanpa `CS_LIVE_APPROVAL`.
8. Uji di Windows: restart PC, autostart, dan restore backup.
