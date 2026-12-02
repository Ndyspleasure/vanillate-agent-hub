"""Sanitasi payload webhook agar aman dijadikan fixture. Struktur dan tipe dipertahankan.

Pemakaian manual: python -m customer_service.sanitize masuk.json keluar.json
Tidak ada nilai pelanggan yang tersisa: nomor, nama, isi pesan, URL, token, dan ID dipseudonimkan.
Nilai enum hanya dipertahankan bila ada di allowlist; nilai lain disamarkan dan kuncinya dilaporkan.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import secrets
import sys
from pathlib import Path

# Hanya nilai enum yang DIKENAL boleh dipertahankan (dibandingkan tanpa huruf besar kecil).
ENUM_ALLOW = {
    "event_type": {
        "message.received",
        "message.sent",
        "message.delivered",
        "message.read",
        "message.failed",
    },
    "channel": {"whatsapp", "instagram", "messenger"},
    "direction": {"inbound", "outbound"},
    "message_type": {
        "text",
        "image",
        "document",
        "audio",
        "video",
        "template",
        "interactive",
        "media_share",
        "file",
        "sticker",
        "location",
        "contacts",
        "reaction",
    },
    "sender_type": {
        "customer",
        "ai",
        "auto_reply",
        "agent",
        "broadcast",
        "business_app",
        "business",
    },
    "status": {
        "received",
        "queued",
        "pending",
        "sent",
        "delivered",
        "read",
        "failed",
        "deleted",
    },
}
ENUM_REDACTED = "<enum-tidak-dikenal>"

# Nama field yang DIKENAL dari dokumentasi Sambungan (payload webhook, Message History, pembungkus respons).
# Nama lain, sekalipun berbentuk snake_case sederhana, dipseudonimkan karena bisa memuat identitas.
KNOWN_KEYS = {
    # pembungkus webhook
    "event_type",
    "event_id",
    "timestamp",
    "data",
    # data pesan
    "message_id",
    "customer_id",
    "customer_phone",
    "whatsapp_user_id",
    "whatsapp_username",
    "customer_username",
    "instagram_account_id",
    "whatsapp_phone_number_id",
    "channel",
    "direction",
    "message_type",
    "content",
    "caption",
    "filename",
    "media_url",
    "sender_type",
    "status",
    # Message History
    "id",
    "conversation_id",
    "contact",
    "name",
    "phone_number",
    "instagram_username",
    "agent",
    "deleted_by_source",
    "success",
    "pagination",
    "limit",
    "has_more",
    "next_cursor",
}
# Nama header yang dikenal. Nilainya tetap disamarkan kecuali event dan content-type yang valid.
KNOWN_HEADERS = {
    "x-sambungan-event",
    "x-sambungan-delivery",
    "x-sambungan-idempotency-key",
    "content-type",
    "content-length",
    "user-agent",
    "accept",
    "accept-encoding",
    "host",
    "connection",
}
# Bentuk yang boleh DIDAFTARKAN Founder lewat --allow-header atau CS_CAPTURE_ALLOW_HEADERS setelah diperiksa:
# hanya huruf (tanpa angka, titik, atau @), jadi nomor telepon atau email tidak mungkin lolos sebagai nama.
# Bentuk ini BUKAN pengecualian otomatis; nama header yang belum didaftarkan tetap dipseudonimkan.
SAFE_HEADER_NAME = re.compile(r"x-sambungan-[a-z]{2,20}(?:-[a-z]{2,20}){0,2}")
ID_KEYS = re.compile(r"(^id$|_id$)")
PHONE_KEYS = {"customer_phone", "phone_number", "phone"}
CONTENT_KEYS = {"content", "caption", "text", "body"}
URL_KEYS = re.compile(r"url$")
TS_KEYS = {"timestamp", "created_at", "sent_at"}
DROP_HEADERS = {
    "authorization",
    "cookie",
    "x-sambungan-signature",
    "cf-connecting-ip",
    "x-forwarded-for",
    "x-real-ip",
}
CONTENT_TYPES = {"application/json"}
SAFE_KEY = re.compile(
    r"^[a-z][a-z0-9_]{0,39}$"
)  # bentuk yang boleh dipakai untuk --allow-key


class Sanitizer:
    def __init__(self, extra_keys=(), extra_headers=()):
        self._salt = secrets.token_hex(
            8
        )  # acak per eksekusi: pseudonim tidak dapat dibalik
        self.redacted_enum_keys: set[str] = set()
        self.known = KNOWN_KEYS | set(extra_keys)
        self.known_headers = KNOWN_HEADERS | set(extra_headers)
        self.pseudonymized_keys = 0

    def _hash(self, value: str, n: int = 12) -> str:
        return hashlib.sha256((self._salt + value).encode()).hexdigest()[:n]

    def key(self, name: str) -> str:
        """Hanya nama field yang dikenal yang dipertahankan. Selain itu dipseudonimkan."""
        if name in self.known:
            return name
        self.pseudonymized_keys += 1
        return "key_" + self._hash(name, 8)

    def value(self, key: str, v):
        if v is None or isinstance(v, bool):
            return v
        if isinstance(v, (int, float)):
            return 0
        if not isinstance(v, str):
            return v
        if key in ENUM_ALLOW:
            if v.lower() in ENUM_ALLOW[key]:
                return v
            self.redacted_enum_keys.add(key)
            return ENUM_REDACTED
        if key in PHONE_KEYS:
            return "62" + "0" * max(len(re.sub(r"\D", "", v)) - 2, 8)
        if key in TS_KEYS:
            zeroed = re.sub(r"\d", "0", v)
            # tanggal 0000-00-00 tidak valid: pakai tanggal tetap agar payload tetap dapat di-parse
            return (
                "2000-01-01" + zeroed[10:]
                if zeroed.startswith("0000-00-00")
                else zeroed
            )
        if key in CONTENT_KEYS:
            return f"<isi {len(v)} karakter>"
        if URL_KEYS.search(key):
            return "https://example.invalid/media"
        if ID_KEYS.search(key):
            return "id_" + self._hash(v)
        return "<disamarkan>"

    def walk(self, key: str, node):
        if isinstance(node, dict):
            return {
                self.key(k): self.walk(k if k in self.known else "", v)
                for k, v in node.items()
            }
        if isinstance(node, list):
            return [self.walk(key, v) for v in node]
        return self.value(key, node)

    def header_name(self, name: str) -> str:
        if is_known_header(name, self.known_headers):
            return name
        self.pseudonymized_keys += 1
        return "x-redacted-" + self._hash(name, 8)


def is_known_header(name: str, known=KNOWN_HEADERS) -> bool:
    return name in known


def sanitize_payload(
    payload, headers: dict | None = None, extra_keys=(), extra_headers=()
) -> dict:
    s = Sanitizer(extra_keys, extra_headers)
    clean = s.walk("", payload)
    out_headers = {}
    for raw_name, val in (headers or {}).items():
        name = str(raw_name).lower()
        if name in DROP_HEADERS:
            continue
        out_name = s.header_name(name)
        if name == "x-sambungan-event" and str(val).lower() in ENUM_ALLOW["event_type"]:
            out_headers[out_name] = val
        elif (
            name == "content-type"
            and str(val).split(";")[0].strip().lower() in CONTENT_TYPES
        ):
            out_headers[out_name] = val
        else:
            out_headers[out_name] = "<disamarkan>"
    # Jangan mengarang header: catat apa adanya (hilang, sama dengan event_id, atau berbeda).
    lowered = {str(k).lower(): v for k, v in (headers or {}).items()}
    original_id = payload.get("event_id") if isinstance(payload, dict) else None
    sent = lowered.get("x-sambungan-delivery")
    if sent in (None, ""):
        delivery = "absent"
    elif sent == original_id:
        delivery = "match"
        if isinstance(clean, dict) and isinstance(clean.get("event_id"), str):
            out_headers["x-sambungan-delivery"] = clean[
                "event_id"
            ]  # pasangan tetap konsisten
    else:
        delivery = "differs"
    return {
        "provenance": "sanitized-real-capture",
        "redacted_enum_keys": sorted(
            s.redacted_enum_keys
        ),  # periksa manual: nilainya tidak dikenal
        "pseudonymized_key_count": s.pseudonymized_keys,  # nama field/header tak dikenal yang disamarkan
        "delivery_header": delivery,
        "headers": out_headers,
        "payload": clean,
    }


def assert_clean(
    original,
    sanitized_text: str,
    headers: dict | None = None,
    extra_keys=(),
    extra_headers=(),
) -> list[str]:
    """Kembalikan temuan kebocoran: nilai asli (>= 4 karakter), nama kunci tak dikenal, atau header asli.

    Yang dikecualikan hanya enum dikenal, nama field yang ada di allowlist, dan nama atau nilai header yang
    memang dipertahankan secara sah.
    """
    leaks: list[str] = []
    known = KNOWN_KEYS | set(extra_keys)

    def visit(key, node):
        if isinstance(node, dict):
            for k, v in node.items():
                if (
                    k not in known
                    and json.dumps(k, ensure_ascii=False) in sanitized_text
                ):
                    leaks.append(f"key:{k}")
                visit(k if k in known else "", v)
        elif isinstance(node, list):
            for v in node:
                visit(key, v)
        elif isinstance(node, str) and len(node) >= 4 and node in sanitized_text:
            if key in ENUM_ALLOW and node.lower() in ENUM_ALLOW[key]:
                return
            leaks.append(key)

    visit("", original)
    for raw_name, val in (headers or {}).items():
        name = str(raw_name).lower()
        if (
            not is_known_header(name, KNOWN_HEADERS | set(extra_headers))
            and name not in DROP_HEADERS
            and json.dumps(name) in sanitized_text
        ):
            leaks.append(f"header:{name}")
        kept = (
            name == "x-sambungan-event" and str(val).lower() in ENUM_ALLOW["event_type"]
        ) or (
            name == "content-type"
            and str(val).split(";")[0].strip().lower() in CONTENT_TYPES
        )
        if not kept and len(str(val)) >= 4 and str(val) in sanitized_text:
            leaks.append(f"header-value:{name}")
    return leaks


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="python -m customer_service.sanitize")
    p.add_argument("source", type=Path)
    p.add_argument("target", type=Path)
    p.add_argument(
        "--allow-key",
        action="append",
        default=[],
        help="nama field yang sudah diperiksa manual dan aman dipertahankan (hanya huruf kecil, angka, garis bawah)",
    )
    p.add_argument(
        "--allow-header",
        action="append",
        default=[],
        help="nama header x-sambungan-... yang sudah diperiksa manual (hanya huruf dan tanda hubung)",
    )
    a = p.parse_args(argv)
    bad = [k for k in a.allow_key if not SAFE_KEY.match(k)]
    if bad:
        print(f"GAGAL: --allow-key tidak valid: {bad}", file=sys.stderr)
        return 2
    bad_headers = [h for h in a.allow_header if not SAFE_HEADER_NAME.fullmatch(h)]
    if bad_headers:
        print(f"GAGAL: --allow-header tidak valid: {bad_headers}", file=sys.stderr)
        return 2
    raw = json.loads(a.source.read_text(encoding="utf-8"))
    headers = raw.get("headers") if isinstance(raw, dict) and "payload" in raw else None
    payload = raw["payload"] if headers is not None else raw
    result = sanitize_payload(payload, headers, a.allow_key, a.allow_header)
    text = json.dumps(result, indent=2, ensure_ascii=False)
    leaks = assert_clean(payload, text, headers, a.allow_key, a.allow_header)
    if leaks:
        print(f"GAGAL: data asli masih ada di {leaks}", file=sys.stderr)
        return 1
    a.target.write_text(text + "\n", encoding="utf-8")
    if result["redacted_enum_keys"] or result["pseudonymized_key_count"]:
        print(
            f"PERIKSA: enum disamarkan pada {result['redacted_enum_keys']}; "
            f"{result['pseudonymized_key_count']} nama field/header tak dikenal dipseudonimkan "
            "(gunakan --allow-key hanya setelah memeriksa nama itu tidak memuat data pribadi)"
        )
    print(f"tersimpan: {a.target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
