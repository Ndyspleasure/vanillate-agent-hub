"""Sanitasi payload webhook agar aman dijadikan fixture. Struktur, tipe, dan nilai enum dipertahankan.

Pemakaian manual: python -m customer_service.sanitize masuk.json keluar.json [--event message.sent]
Tidak ada nilai pelanggan yang tersisa: nomor, nama, isi pesan, URL media, dan ID dipseudonimkan.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import secrets
import sys
from pathlib import Path

KEEP_VALUES = {
    "event_type",
    "channel",
    "direction",
    "message_type",
    "sender_type",
    "status",
}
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


class Sanitizer:
    def __init__(self):
        self._salt = secrets.token_hex(
            8
        )  # acak per eksekusi: pseudonim tidak dapat dibalik

    def _pseudo(self, value: str) -> str:
        return "id_" + hashlib.sha256((self._salt + value).encode()).hexdigest()[:12]

    def value(self, key: str, v):
        if v is None or isinstance(v, bool):
            return v
        if isinstance(v, (int, float)):
            return 0
        if isinstance(v, str):
            if key in KEEP_VALUES:
                return v
            if key in PHONE_KEYS:
                return "62" + "0" * max(len(re.sub(r"\D", "", v)) - 2, 8)
            if key in TS_KEYS:
                return (
                    re.sub(r"\d", "0", v)
                    if not re.match(r"^\d{4}-\d{2}-\d{2}T", v)
                    else "2000-01-01T"
                    + v[11:].translate(str.maketrans("0123456789", "0000000000"))
                )
            if key in CONTENT_KEYS:
                return f"<isi {len(v)} karakter>"
            if URL_KEYS.search(key):
                return "https://example.invalid/media"
            if ID_KEYS.search(key):
                return self._pseudo(v)
            return "<disamarkan>"
        return v

    def walk(self, key: str, node):
        if isinstance(node, dict):
            return {k: self.walk(k, v) for k, v in node.items()}
        if isinstance(node, list):
            return [self.walk(key, v) for v in node]
        return self.value(key, node)


def sanitize_payload(payload, headers: dict | None = None) -> dict:
    s = Sanitizer()
    out_headers = {}
    for name, val in (headers or {}).items():
        name = name.lower()
        if name in DROP_HEADERS:
            continue
        out_headers[name] = (
            val if name in ("x-sambungan-event", "content-type") else "<disamarkan>"
        )
    event = payload.get("event_type") if isinstance(payload, dict) else None
    clean = s.walk("", payload)
    if (
        isinstance(clean, dict) and event
    ):  # event_id harus tetap cocok dengan header delivery
        out_headers["x-sambungan-delivery"] = clean.get("event_id", "")
    return {
        "provenance": "sanitized-real-capture",
        "headers": out_headers,
        "payload": clean,
    }


def assert_clean(original, sanitized_text: str) -> list[str]:
    """Kembalikan nilai asli (string >= 6 karakter, bukan enum) yang masih muncul di hasil."""
    leaks: list[str] = []

    def visit(key, node):
        if isinstance(node, dict):
            for k, v in node.items():
                visit(k, v)
        elif isinstance(node, list):
            for v in node:
                visit(key, v)
        elif (
            isinstance(node, str)
            and key not in KEEP_VALUES
            and len(node) >= 6
            and node in sanitized_text
        ):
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
    print(f"tersimpan: {a.target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
