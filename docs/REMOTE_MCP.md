# Konektor Claude Pro melalui HTTPS

**Keputusan Founder.** Endpoint resmi adalah https://mcp.vanillate.id/mcp. Akses baca untuk vanillate-bot dan vanillate-web. Dashboard menggunakan hostname tersendiri. SQLite, Ollama dan MCP stdio tetap di komputer Founder.

**Deployment.** Gunakan proyek Vercel terpisah dengan Root Directory `remote-mcp`, Node 24 dan branch main. Modul menggunakan MCP SDK Streamable HTTP stateless. Tanpa konfigurasi OAuth lengkap fungsi mengembalikan 503. Setelah terkonfigurasi, permintaan tanpa login menerima 401 beserta alamat metadata OAuth. Arahkan hanya subdomain mcp ke record yang disediakan Vercel dan tunggu sertifikat aktif.

**Login sekali di Claude.** Gunakan authorization server OAuth yang mendukung authorization code + PKCE S256, discovery, serta access token JWT RS256/ES256 untuk resource persis https://mcp.vanillate.id/mcp. Daftarkan aplikasi Claude dengan callback resmi yang ditampilkan/didokumentasikan oleh Claude. Sediakan refresh token sesuai kebijakan issuer. Daftarkan scope hub.read. Di pengaturan lanjutan konektor Claude isi client ID dan, jika diperlukan oleh issuer, client secret. Server memeriksa issuer, expiry, audience, subject Founder, ID aplikasi dan scope pada setiap permintaan. Isi server-side Vercel Production Environment:

| Variabel | Nilai |
|---|---|
| MCP_OAUTH_ISSUER | Identifier issuer HTTPS persis, termasuk trailing slash jika ada |
| MCP_OAUTH_JWKS | URL HTTPS public signing keys yang dipublikasikan issuer |
| MCP_ALLOWED_SUBJECT | `sub` akun Founder pada issuer tersebut (mendukung daftar dipisah koma) |
| MCP_CLAUDE_CLIENT_ID | ID aplikasi OAuth yang dipakai Claude |
| MCP_ALLOWED_CLIENT_IDS | *(Opsional)* ID klien OAuth tambahan yang disetujui, dipisah koma |
| MCP_ALLOWED_ORIGINS | *(Opsional)* Origin HTTPS tambahan untuk CORS/browser MCP clients, dipisah koma |
| MCP_RESOURCE_URL | *(Opsional)* Override URL resource (bawaan `https://mcp.vanillate.id/mcp`) |
| HUB_BRIDGE_ORIGIN | Origin HTTPS gateway privat yang menerima permintaan dari Vercel |
| HUB_BRIDGE_TIMEOUT_MS | *(Opsional)* Timeout panggilan bridge dalam ms (`1000`–`25000`, bawaan `8000`) |
| HUB_BOT_READER, HUB_WEB_READER | Dua token Reader Hub terpisah, masing-masing dengan scope proyek terkait |
| HUB_ECOSYSTEM_READER | *(Opsional)* Token Reader untuk `vanillate-ecosystem`; otomatis mengaktifkan proyek tersebut di MCP bila diisi |
| HUB_STATUS_TOKEN | *(Opsional)* Token Reader khusus untuk probe `GET /api/computer-status` (fallback ke token Reader proyek pertama bila kosong) |

Rute minimum bridge adalah `GET /projects/{project}/context`. Untuk memanfaatkan fitur penuh Remote MCP v2.0, izinkan pula rute baca berikut pada gateway yang disetujui: `GET /projects/{project}/map`, `GET /projects/{project}/resources/{id}`, `GET /projects/{project}/jobs`, dan `GET /api/computer-status`. Jika rute `/resources/{id}` belum dibuka di bridge, tool `get_resource` otomatis fallback ke `/context`. Komputer memulai tunnel keluar. Langkah konfigurasi PC perlu dilakukan pada komputer Founder. Gunakan pengaturan Environment Variables untuk nilai rahasia dan redeploy setelah konfigurasi. Token OAuth berakhir di MCP; panggilan ke PC memakai token Reader masing-masing.

**Kapabilitas Remote MCP v2.0 (read-only):**
- **Tools:** `list_projects`, `get_project_context`, `get_project_map`, `get_resource`, `list_recent_jobs`, dan `get_hub_status` (semua mengembalikan kode error terstruktur tanpa membocorkan kredensial bila PC offline atau rute belum dibuka).
- **Resources:** `vanillate://projects`, `vanillate://status`, dan `vanillate://projects/{project}/map`.
- **Prompts:** `project_briefing` dan `impact_review`.
- **Discovery & Health:** `/.well-known/oauth-protected-resource/mcp` dan `/.well-known/oauth-protected-resource` (dengan header CORS & `OPTIONS`), serta `/health` (status konfigurasi non-rahasia).

Akses fallback Git tetap melalui konektor GitHub resmi.

**Verifikasi.** Jalankan `npm ci` dan `npm test` dari `remote-mcp`. Setelah deployment, uji `/health`, discovery `/.well-known/oauth-protected-resource/mcp`, dan respons `401` dari jaringan eksternal, lanjutkan login OAuth lalu panggil `get_hub_status` dan `get_project_context` untuk setiap proyek. Aktifkan konektor untuk penggunaan rutin setelah tes live berhasil.

## Supabase CMS yang disetujui Founder

Issuer produksi adalah https://lvfwopnvvqncopvathop.supabase.co/auth/v1 (CMS | VANILLATE). Vercel Production menyimpan MCP_OAUTH_ISSUER dan MCP_OAUTH_JWKS. Untuk issuer ini metadata MCP meminta scope OIDC openid. Izin API diperiksa secara terpisah melalui claim access token yang ditandatangani, hub_permission=hub.read, bersama subject, client_id dan audience khusus MCP. Token login CMS biasa ditolak.

Di Authentication → OAuth Server, aktifkan server dengan registrasi klien manual, lalu daftarkan klien khusus Claude dan callback persis dari konfigurasi Claude. Authorization Path harus menunjuk halaman consent yang berfungsi pada Site URL CMS. Halaman itu menangani authorization_id, meminta login bila perlu, menampilkan klien dan menyediakan pilihan Allow/Deny melalui API persetujuan Supabase. Pastikan tersedia sebelum menguji pengguna akhir.

Pada custom access token hook CMS, tambahkan aud=https://mcp.vanillate.id/mcp dan hub_permission=hub.read hanya untuk pasangan client_id Claude dan user_id Founder yang disetujui. Pertahankan claims dan perilaku login lain. Tinjau kebijakan akses CMS sebelum menerbitkan token tersebut: batasi akses Data API, Storage dan fungsi CMS dari klien OAuth khusus ini. Uji bahwa token Claude ditolak di layanan CMS lain, token CMS biasa ditolak di MCP, dan pengguna lain ditolak. Jangan mengganti hook produksi yang sudah ada tanpa meninjau implementasinya. Simpan Client ID dan Auth User UID yang disetujui di Vercel melalui MCP_CLAUDE_CLIENT_ID dan MCP_ALLOWED_SUBJECT; client secret hanya melalui formulir resmi Claude. [Dokumentasi OAuth Supabase](https://supabase.com/docs/guides/auth/oauth-server/getting-started) · [Token dan isolasi klien](https://supabase.com/docs/guides/auth/oauth-server/token-security)
