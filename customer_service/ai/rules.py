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


# Pertanyaan klarifikasi bila pesan pelanggan tidak jelas atau tidak menemukan sumber. Urutan tetap:
# pertama minta penjelasan, kedua minta teks yang muncul. Setelah batas, dialihkan ke admin.
CLARIFY_TEXTS = (
    "Maksudnya bagaimana ya? Boleh dijelaskan lebih detail apa yang ingin kamu tanyakan?",
    "Bisa dituliskan teks yang muncul? Mohon tulis teksnya di sini supaya bisa aku cek di database.",
    "Boleh sebutkan nama fitur atau perintah yang kamu maksud, dan apa yang terjadi saat kamu mencobanya?",
)


# Pengalihan "lunak": admin diberi tanda perhatian, tetapi AI tetap menjawab pertanyaan berikutnya.
# Pengalihan "keras" (pelanggan minta manusia, atau model menilai soal pembayaran/keamanan) menahan AI.
SOFT_HANDOFFS = frozenset(
    {"needs_human:no_source", "needs_human:unclear", "needs_human:bad_output"}
)
CLARIFY_MARK = (
    "[klarifikasi] "  # hanya di catatan draf lokal, tidak pernah dikirim ke pelanggan
)


def clarification_count(previous_drafts) -> int:
    """Berapa kali berturut-turut (terbaru dulu) AI sudah bertanya balik tanpa menjawab."""
    count = 0
    for draft in previous_drafts:
        if (draft or "").startswith(CLARIFY_MARK):
            count += 1
        else:
            break
    return count


DEFAULT_DISCLAIMER = "Jawaban ini dibuat oleh AI, dapat menyebabkan kesalahan."


def _footer(disclaimer: str) -> str:
    return f"_{(disclaimer or DEFAULT_DISCLAIMER).strip()}_"


def with_disclaimer(text: str, disclaimer: str) -> str:
    """Tambahkan label AI di bawah setiap pesan otomatis. Tidak pernah dobel."""
    footer = _footer(disclaimer)
    body = (text or "").rstrip()
    return body if body.endswith(footer) else f"{body}\n\n{footer}"


def strip_disclaimer(text: str | None, disclaimer: str) -> str:
    """Buang label dari pesan lama sebelum dipakai sebagai riwayat untuk model."""
    footer = _footer(disclaimer)
    body = (text or "").rstrip()
    return body[: -len(footer)].rstrip() if body.endswith(footer) else (text or "")


def wants_human(text: str) -> bool:
    return bool(ESCALATE.search(text or ""))


def is_greeting(text: str) -> bool:
    return bool(GREETING.match(text or ""))
