# Fixture webhook Sambungan

Berkas di folder ini **disusun dari dokumentasi resmi** Sambungan (halaman Webhook Events dan
Message History, dibaca 2026-12-02), BUKAN tangkapan payload nyata dari nomor Coexistence.
Semua nilai sintetis: nomor memakai rentang tidak nyata `62800000xxxx`, tanpa secret atau pesan asli.

Sebelum produksi, Founder perlu menangkap payload nyata `message.received`, `message.sent`
(dari WhatsApp Business app dan dari API) serta `message.failed`, menyanitasinya, dan
mencocokkannya dengan fixture ini (lihat `docs/CUSTOMER_SERVICE_AUDIT.md`, bagian blocker).
