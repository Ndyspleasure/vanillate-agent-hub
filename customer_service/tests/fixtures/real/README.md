# Payload NYATA tersanitasi (belum ada)

Folder ini sengaja kosong. Isi hanya dengan keluaran `python -m customer_service.sanitize`
dari payload yang benar-benar diterima dari Sambungan. Prosedur: `docs/CUSTOMER_SERVICE_CAPTURE.md`.
Nama berkas yang diharapkan oleh `test_real_payloads.py`:

- `message_received.json`
- `message_sent_business_app.json` (dikirim dari WhatsApp Business app atau WhatsApp Web)
- `message_sent_api.json` (dikirim lewat Public API)
- `message_failed.json`

Selama berkas belum ada, tesnya tampil sebagai SKIPPED, bukan lulus.
