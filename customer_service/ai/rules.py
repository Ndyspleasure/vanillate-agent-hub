"""Aturan deterministik sebelum model dipanggil. Murah, dapat diuji, dan tidak bisa diakali prompt."""

import re

ESCALATE = re.compile(
    r"\b(admin|manusia|orang asli|cs asli|operator|refund|pengembalian dana|komplain|complain|kecewa|marah|"
    r"bayar|pembayaran|transfer|invoice|tagihan|bukti bayar|dibobol|hack|diretas|bajak|penipuan|scam|"
    r"password|kata sandi|otp|lapor)\b",
    re.I,
)
GREETING = re.compile(
    r"^\s*(halo+|hai+|hi+|hello|selamat (pagi|siang|sore|malam)|assalamu'?alaikum|p|permisi|test|tes)\W*$",
    re.I,
)

HANDOFF_TEXT = (
    "Terima kasih. Pertanyaanmu sudah dicatat untuk ditinjau admin Vanillate. "
    "Saya belum bisa memastikan kapan admin membalas."
)
GREETING_TEXT = "Halo! Saya asisten virtual Vanillate. Ada yang bisa saya bantu?"
MEDIA_TEXT = "Maaf, saya belum bisa membaca gambar, suara, atau berkas. Boleh jelaskan kebutuhanmu lewat teks?"


def wants_human(text: str) -> bool:
    return bool(ESCALATE.search(text or ""))


def is_greeting(text: str) -> bool:
    return bool(GREETING.match(text or ""))
