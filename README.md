# Vanillate Agent Hub

A project context and intelligence index for Vanillate Studio. Register a component, link it to its repository and specification, record a version change, and retrieve the evidence through HTTP or MCP. A local Ollama worker can propose a derived summary. The Founder reviews it before it appears in agent context.

Production architecture is governed by the [Founder decision on Vercel and the personal computer](docs/adr/0002-vercel-personal-computer.md). The commands below run the existing local MVP. GitHub-to-Vercel deployment, a secure bridge, durable offline ingress and scheduled backups are planned work.

## Run locally

Use Python 3.12 on Linux or macOS. Run the following from the repository root. Keep the database on a local disk.

```sh
umask 077
python3.12 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
python -m hub.admin init
python -m uvicorn hub.api:app --host 127.0.0.1 --port 8000 --no-access-log
```

In a second terminal in the same checkout, activate the virtual environment. The following registers a sample component and reads it back. Issuing a credential again rotates it immediately.

```sh
. .venv/bin/activate
export HUB_URL=http://127.0.0.1:8000 HUB_PROJECT=demo
export HUB_TOKEN="$(python -m hub.admin issue studio founder '*')"
curl -fsS -H "Authorization: Bearer $HUB_TOKEN" --json '{"id":"demo","name":"Demo project"}' "$HUB_URL/projects"
curl -fsS -H "Authorization: Bearer $HUB_TOKEN" --json '{"id":"inventory","kind":"component","name":"Inventory","locator":"src/inventory","summary":"Item storage","source":"docs/inventory.md"}' "$HUB_URL/projects/demo/resources"
curl -fsS -H "Authorization: Bearer $HUB_TOKEN" "$HUB_URL/projects/demo/context?q=inventory"
```

For repository and specification links, events, worker setup and review, continue with [the walkthrough](docs/INTERFACES.md). Sample paths are illustrative. Register your own known sources for real projects.

## Verify

```sh
python -m unittest -v
pip install ruff==0.14.5
ruff check hub tests
ruff format --check hub tests
```

Tests use isolated temporary databases, including a real loopback HTTP service and an MCP client/server handshake over stdio. The worker test supplies deterministic Ollama HTTP responses. No model download or provider account is required.

## Project references

- [Founder project brief](docs/PROJECT_BRIEF.md)
- [Architecture, flow and database model](docs/ARCHITECTURE.md)
- [Architecture decisions and alternatives](docs/adr/0001-initial-slice.md)
- [API, MCP, Claude hook and Ollama interfaces](docs/INTERFACES.md)
- [Security, deployment and recovery](docs/OPERATIONS.md)

## Main Hub Admin & Atlas proyek

- **Produksi (`https://dashboard.vanillate.id`):** Menyediakan **Pusat Admin & Link Login** (direktori terpusat 33 layanan meliputi CMS utama 66 halaman, Vanillate Forms, Vanillate Mail, seluruh halaman login web, produk web, dan konsol infrastruktur) serta **Atlas & Peta Arsitektur**. Masuk menggunakan akun pengurus terdaftar di Supabase **CMS | VANILLATE** (peran `owner` atau `admin`, mendukung kata sandi maupun kode OTP email). Sesi dijaga cookie `HttpOnly` bertanda tangan HMAC di sisi server Vercel, dan direktori tetap aktif 24/7 meskipun PC Hub lokal sedang mati.
- **Lokal (`http://127.0.0.1:8000/dashboard/`):** Setelah menjalankan Uvicorn, buka dashboard lokal lalu pilih **Hubungkan Hub** dengan token Reader atau Founder. Sesi baca membuka baik **Pusat Admin & Link Login** (`GET /portals`) maupun graf proyek langsung (`GET /projects/{id}/map` + SSE stream).

Lihat [peta ekosistem & Main Hub Admin](docs/VANILLATE_MAP.md) untuk daftar lengkap proyek (`vanillate-admin`, `vanillate-ecosystem`, `vanillate-bot`, `vanillate-web`) dan petunjuk impor katalog (`python -m hub.seed`).

## Status komputer dan konteks Git

Dashboard memeriksa keterjangkauan backend lokal setiap 30 detik selama tab terlihat dan pengguna sudah masuk. Agen di perangkat lain dapat menggunakan [prosedur pemeriksaan Git](AGENTS.md) saat MCP atau backend lokal tidak tersedia.
