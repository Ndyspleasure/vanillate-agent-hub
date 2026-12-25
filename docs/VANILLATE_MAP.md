# Atlas Vanillate & Main Hub Admin · 25 Desember 2026

Founder menetapkan dua proyek utama, bot Discord **Vanillate.ID** dan **website vanillate.id**, ditambah **Main Hub Admin** (`dashboard.vanillate.id`) sebagai satu pintu seluruh CMS, Vanillate Forms, Webmail, dan link login ekosistem. Database Media menyimpan aset. **Vanillate Match** adalah bot kedua yang mengelola sesi DM sendiri. Peta terdiri dari satu direktori portal admin (`vanillate-admin`), satu ikhtisar lintas-repo (`vanillate-ecosystem`), dan dua peta modul terperinci (`vanillate-bot`, `vanillate-web`). Setiap peta menjadi satu scope akses Hub.

| Peran | Revisi sumber pada main | Titik masuk |
|---|---|---|
| Main Hub Admin | `dashboard.vanillate.id` (`hub/catalog/portals.json` & `vanillate.json`) | Direktori 33 layanan/login/CMS/form (`api/hub-data.mjs`, `api/admin-auth.mjs`, `hub/web/`) |
| Bot utama | [Vanillate.ID @ 16e9355](https://github.com/Ndyspleasure/Vanillate.ID/tree/16e9355844a992b0377756bcc49bce605caa663d) | Node.js, discord.js, index.js, src/commands, src/events, activity, topup/relay |
| Website utama | [vanillate-website @ bc2179d](https://github.com/Ndyspleasure/vanillate-website/tree/bc2179dd4bc1a9fab268e15acc72d4cd366e65cb) | Astro, src/pages, src/lib, supabase, personal-site, workflow GitHub Pages |
| Forms internal | [form @ 486d29f](https://github.com/Ndyspleasure/form/tree/486d29f63dd4d68b5e8c436c1744326698fcee4a) | Next.js, Better Auth, Neon Postgres (`form.vanillate.id/login`, `/admin`, `/f/{publicId}`) |
| Email & Webmail | [vanillate-mail @ a91cf21](https://github.com/Ndyspleasure/vanillate-mail/tree/a91cf216e1df83e86c087aae33db5d7c2a30f746) | Cloudflare Worker, Stalwart VPS, Cloudflare Access (`inbox.vanillate.id`, `api.vanillate.id`) |
| Media | [database-media-web @ 2b25e98](https://github.com/Ndyspleasure/database-media-web/tree/2b25e987a005c3ceac86cdc0344bb968e7fc7201) | gifs, story-media, tebak-gambar, tebak-kata, tools |
| Bot match | [AnonymousBotDiscord @ 7aca8a9](https://github.com/Ndyspleasure/AnonymousBotDiscord/tree/7aca8a95f9771d3d0b96b21a9bc3e25b514b0c24) | src/matching.js, src/relay.js, src/store.js |

Saat inspeksi, HEAD bawaan repo media mengarah ke cabang lain. Atlas memakai main untuk inventaris media dan memeriksa SHA konsumen secara terpisah.

## Kontrak antarproyek

| Perubahan yang hendak ditelusuri | Mulai di sini | Lanjutkan ke |
|---|---|---|
| Admin membuka CMS, Form, Mail, atau link login | Main Hub Admin, `https://dashboard.vanillate.id` (`hub/catalog/portals.json`) | Masing-masing layanan memverifikasi sesi resminya sendiri (Supabase CMS, Better Auth, Cloudflare Access, atau Discord OAuth). Hub tidak pernah menyimpan kredensial eksternal. |
| Admin mengubah konfigurasi server | Website, docs/DASHBOARD-SERVER.md dan src/lib/dashboard | Bot, docs/dashboard-sync.md dan src/dashboard. Website mengirim konfigurasi yang diinginkan, bot mengeksekusinya. |
| Admin membuka ringkasan game/sosial/server | Website, docs/CMS-BACA-DATABASE-BOT.md dan src/lib/cms-read | Bot, src/cms/registry.js dan src/cms/handlers/read.js. Dokumen mencatat permintaan melalui bot_commands, hasil agregat, serta reuse singkat. |
| Harga, rilis, dan konten bot di situs | Website, docs/AUTO-SYNC-DATA.md, docs/PIPELINE-TERBIT.md dan .github/workflows/sync-data.yml | Periksa sumber data bot pada revisi yang dipakai workflow. |
| Gambar Vanillate Story berubah | Bot, src/game/story/media.js | URL bawaan jsDelivr mengacu ke [story-media @ 6f64399](https://github.com/Ndyspleasure/database-media-web/tree/6f6439967e74f1e1b8b0901124e75c828536180d/story-media). |
| Pemain masuk ke Match | Bot utama, src/social/hub/views.js | Match, README.md dan src/matching.js. Social Hub menampilkan tautan instalasi. |

## Hub dan domain

Dari checkout Hub, dengan `HUB_DB` menunjuk database yang sudah diinisialisasi dan `HUB_TOKEN` berisi kredensial Founder global, jalankan:

```sh
python -m hub.seed
# Untuk memperbarui database lokal yang sudah pernah diimpor ke revisi katalog terbaru:
python -m hub.seed --sync
```

Impor mengisi proyek `vanillate-admin`, `vanillate-ecosystem`, `vanillate-bot`, dan `vanillate-web` dalam satu transaksi.

Di produksi Vercel (`dashboard.vanillate.id`), `scripts/build-web.mjs` hanya memaketkan kerangka antarmuka (`dist/`), sementara katalog portal dan Atlas dibaca di sisi server melalui `/api/hub-data` setelah sesi cookie HttpOnly `__Host-vanillate_hub` terverifikasi terhadap tabel `admin_users` (`owner` atau `admin`) di proyek Supabase **CMS | VANILLATE**. Direktori Admin tetap beroperasi penuh 24/7 meskipun PC Hub lokal sedang offline.
