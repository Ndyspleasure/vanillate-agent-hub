# Knowledge base Vanillate.ID

Paket bantuan berbahasa Indonesia untuk LLM lokal dengan 340 artikel dan 902 variasi pertanyaan. Riset diperiksa pada 2 Desember 2026 memakai kode, dokumentasi, dan FAQ resmi. Setiap artikel menjawab satu masalah dan menyertakan variasi pertanyaan serta rujukan. Nilai bawaan yang dapat berubah dijelaskan sesuai konteksnya.

| Bidang | Artikel |
|---|---:|
| Game Hub, Sambung Kata, dan game Discord | 59 |
| Troubleshooting Discord | 53 |
| Troubleshooting Discord lanjutan | 23 |
| Troubleshooting Vanillate.ID lanjutan | 18 |
| Onboarding, tiket, akun, privasi, dan Vani Poin | 48 |
| Dashboard, Server Hub dan izin bot | 44 |
| Social Hub, Share Server, Showcase, Match, dan Vani | 43 |
| Discord Activity, UNO Activity, dan Vanillate Dungeon Solo/Party | 35 |
| Website, katalog, jalur bantuan, dan Partnership | 17 |

## Troubleshooting lanjutan

- `entries/discord_troubleshooting.json` mencakup diagnosis klien dan jaringan, aplikasi yang dipasang ke akun atau server, izin command, persyaratan voice DAVE, kode audio dan streaming, PlayStation dan Xbox, pencarian, lampiran lama, dan pemulihan akun.
- `entries/bot_troubleshooting.json` mencakup kode galat Discord yang terlihat ketika memakai Vanillate.ID, alur konfigurasi lama, panel Verification, perbedaan `/rank` dan EXP Sambung Kata, kartu hasil sementara, Sapa Voice, Tebak Lagu, dan penerapan Dashboard.

Untuk gangguan yang sedang berlangsung, cek status langsung dan bandingkan cakupan gejala pada perangkat, channel, atau server. [Discord Status](https://discordstatus.com/) · [Support Vanillate](https://vanillate.id/support/)

## Mengekspor paket

Jalankan dari root checkout Agent Hub.

```sh
python knowledge_pack/build_corpus.py --output data/customer-service/review/vanillate-knowledge
```

Folder keluaran harus kosong. Folder `markdown/` memuat satu artikel per berkas dengan front matter yang dibaca Customer Service. Berkas `vanillate-knowledge.jsonl` memuat ID, judul, variasi pertanyaan, jawaban, kategori, status, tanggal pemeriksaan sumber, dan seluruh rujukan.

Data sumber yang dapat disunting ada di `entries/`. `eval/cases.json` dan `eval/results.json` berisi skenario pencarian dan hasilnya. Untuk pertanyaan dalam cakupan, artikel yang diharapkan harus muncul dalam lima hasil teratas.

## Memakai di Customer Service Agent Hub

1. Tinjau artikel yang ingin dipakai. Field `status` pada paket adalah `draft`. Loader hanya mengindeks `approved` dengan `last_verified_at` yang valid dan masih dalam batas umur knowledge.
2. Pada salinan artikel yang disetujui, ubah `status` menjadi `approved` dan isi `last_verified_at` dengan tanggal verifikasi dalam format `YYYY-MM-DD`. Salin artikel pilihan ke `data/customer-service/knowledge/` pada komputer layanan. Simpan hasil tinjauan di direktori data lokal yang diabaikan Git.
3. Dari root checkout Hub, jalankan `python -m customer_service.cli reindex`. Jalankan evaluasi dan uji draf balasan dalam lingkungan staging dengan `CS_OUTBOUND_MODE=off` sebelum digunakan untuk pelanggan. [Panduan Customer Service](https://github.com/Ndyspleasure/vanillate-agent-hub/blob/90ef6f92292db00d1123673624ffeb8a1e6f4a25/customer_service/README.md) · [Prosedur staging](https://github.com/Ndyspleasure/vanillate-agent-hub/blob/90ef6f92292db00d1123673624ffeb8a1e6f4a25/docs/CUSTOMER_SERVICE_STAGING.md)

Ulangi uji tanpa menyentuh knowledge atau SQLite layanan. Perintah ini menguji paket draft terlebih dahulu, lalu membuat salinan berstatus approved di direktori sementara untuk menguji retrieval.

```sh
python knowledge_pack/eval/check_with_hub.py --hub-root . --markdown data/customer-service/review/vanillate-knowledge/markdown
```

Baseline kode mengikuti Hub `c1123fa`, bot `8ff4ecc`, website `68033f0`, dan Vanillate Match `7aca8a9`. Retrieval diuji pada SQLite FTS5 bawaan Hub. Kualitas balasan Ollama di komputer Founder, isi CMS aktif, ketersediaan fitur produksi, saldo, dan konfigurasi server individual masih perlu diperiksa melalui sumber atau jalur support yang sesuai. [Hub](https://github.com/Ndyspleasure/vanillate-agent-hub/tree/c1123fae0fbda1a64de947a72aedd0a076fe6930/customer_service) · [Bot](https://github.com/Ndyspleasure/Vanillate.ID/tree/8ff4ecc739dcf53745653bd40ad07c9c337be3ec) · [Website](https://github.com/Ndyspleasure/vanillate-website/tree/68033f0202cac94dec949d6f8970a5e7cf884c90) · [Match](https://github.com/Ndyspleasure/AnonymousBotDiscord/tree/7aca8a95f9771d3d0b96b21a9bc3e25b514b0c24)

## Memakai JSONL di agen LLM lain

Gunakan `title`, `questions`, dan `answer` sebagai teks yang diindeks. Simpan `id` dan `sources` bersama hasil pencarian agar jawaban bisa ditelusuri. Pilih sedikit artikel relevan per pertanyaan. Pertahankan status `draft` sampai peninjauan selesai. Tanya Asisten di repo bot Discord memiliki loader sendiri. Paket ini langsung mengikuti format layanan Customer Service Agent Hub. [Loader bot Discord](https://github.com/Ndyspleasure/Vanillate.ID/blob/8ff4ecc739dcf53745653bd40ad07c9c337be3ec/src/support/ai/knowledge.js)

Pada pertanyaan yang ambigu, minta satu pembeda yang berguna, misalnya apakah masalah terjadi di Game Hub, Discord Activity, atau Dashboard. Gunakan sumber langsung untuk status Discord. Untuk pemeriksaan saldo, transaksi, pembayaran, akses akun, atau insiden keamanan, arahkan ke Tim Support dan gunakan bahasa yang sesuai dengan tindakan yang benar-benar terjadi. [Discord Status](https://discordstatus.com/) · [Support Vanillate](https://vanillate.id/support/)
