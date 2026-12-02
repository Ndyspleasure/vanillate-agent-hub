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
KEY_OK = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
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


class Sanitizer:
    def __init__(self):
        self._salt = secrets.token_hex(
            8
        )  # acak per eksekusi: pseudonim tidak dapat dibalik
        self.redacted_enum_keys: set[str] = set()

    def _hash(self, value: str, n: int = 12) -> str:
        return hashlib.sha256((self._salt + value).encode()).hexdigest()[:n]

    def key(self, name: str) -> str:
        """Kunci yang bukan snake_case sederhana (mis. nomor telepon sebagai kunci) diganti."""
        return name if KEY_OK.match(name) else "key_" + self._hash(name, 8)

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
                self.key(k): self.walk(k if KEY_OK.match(k) else "", v)
                for k, v in node.items()
            }
        if isinstance(node, list):
            return [self.walk(key, v) for v in node]
        return self.value(key, node)


def sanitize_payload(payload, headers: dict | None = None) -> dict:
    s = Sanitizer()
    clean = s.walk("", payload)
    out_headers = {}
    for name, val in (headers or {}).items():
        name = name.lower()
        if name in DROP_HEADERS:
            continue
        if name == "x-sambungan-event" and str(val).lower() in ENUM_ALLOW["event_type"]:
            out_headers[name] = val
        elif (
            name == "content-type"
            and str(val).split(";")[0].strip().lower() in CONTENT_TYPES
        ):
            out_headers[name] = val
        else:
            out_headers[name] = "<disamarkan>"
    if isinstance(clean, dict) and isinstance(clean.get("event_id"), str):
        out_headers["x-sambungan-delivery"] = clean[
            "event_id"
        ]  # tetap cocok dengan event_id
    return {
        "provenance": "sanitized-real-capture",
        "redacted_enum_keys": sorted(
            s.redacted_enum_keys
        ),  # periksa manual: nilainya tidak dikenal
        "headers": out_headers,
        "payload": clean,
    }


def assert_clean(original, sanitized_text: str) -> list[str]:
    """Kembalikan kunci yang nilai aslinya (>= 4 karakter) masih muncul di hasil.

    Hanya enum yang ada di allowlist dikecualikan.
    """
    leaks: list[str] = []

    def visit(key, node):
        if isinstance(node, dict):
            for k, v in node.items():
                visit(k, v)
                if len(k) >= 4 and not KEY_OK.match(k) and k in sanitized_text:
                    leaks.append(f"key:{k}")
        elif isinstance(node, list):
            for v in node:
                visit(key, v)
        elif isinstance(node, str) and len(node) >= 4 and node in sanitized_text:
            if key in ENUM_ALLOW and node.lower() in ENUM_ALLOW[key]:
                return
            leaks.append(key)

    visit("", original)
    return leaks


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="python -m customer_service.sanitize")
    p.add_argument("source", type=Path)
    p.add_argument("target", type=Path)
    a = p.parse_args(argv)
    raw = json.loads(a.source.read_text(encoding="utf-8"))
    headers = raw.get("headers") if isinstance(raw, dict) and "payload" in raw else None
    payload = raw["payload"] if headers is not None else raw
    result = sanitize_payload(payload, headers)
    text = json.dumps(result, indent=2, ensure_ascii=False)
    leaks = assert_clean(payload, text)
    if leaks:
        print(f"GAGAL: nilai asli masih ada di kunci {leaks}", file=sys.stderr)
        return 1
    a.target.write_text(text + "\n", encoding="utf-8")
    if result["redacted_enum_keys"]:
        print(
            f"PERIKSA: nilai enum tidak dikenal disamarkan pada {result['redacted_enum_keys']}"
        )
    print(f"tersimpan: {a.target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
