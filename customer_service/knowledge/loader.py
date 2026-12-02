from __future__ import annotations

import datetime
import hashlib
import re
from dataclasses import dataclass
from pathlib import Path

_FRONT = re.compile(r"\A---\s*\n(.*?)\n---\s*\n?", re.S)
_HEADING = re.compile(r"^#\s+(.+?)\s*$", re.M)


@dataclass(frozen=True)
class Document:
    path: str
    doc_id: str
    title: str
    status: str  # "approved" (aktif) atau "retired" (tidak dipakai AI)
    last_verified_at: str  # tanggal ubah berkas, hanya informasi
    source: str
    owner: str
    sha256: str
    body: str


class KnowledgeError(ValueError):
    pass


def is_excluded_path(path: Path, root: Path) -> bool:
    """Berkas atau folder berawalan '_' tidak dipakai AI (untuk catatan pribadi, contoh, atau draf)."""
    return any(part.startswith("_") for part in path.relative_to(root).parts)


def parse_document(path: Path, root: Path) -> Document:
    """Semua dokumen di folder knowledge langsung aktif. Front matter opsional.

    Judul diambil dari front matter, lalu heading pertama, lalu nama berkas. Nilai `status` apa pun selain
    `retired` diabaikan, dan tidak ada tanggal verifikasi yang diwajibkan.
    """
    raw = path.read_bytes()
    text = raw.decode("utf-8")
    match = _FRONT.match(text)
    meta: dict[str, str] = {}
    body = text
    if match:
        body = text[match.end() :]
        for line in match.group(1).splitlines():
            if ":" in line and not line.lstrip().startswith("#"):
                key, _, value = line.partition(":")
                meta[key.strip()] = value.strip().strip('"').strip("'")
    heading = _HEADING.search(body)
    title = meta.get("title") or (heading.group(1) if heading else path.stem)
    modified = datetime.date.fromtimestamp(path.stat().st_mtime).isoformat()
    return Document(
        path=path.relative_to(root).as_posix(),
        doc_id=path.stem,
        title=title,
        status="retired" if meta.get("status") == "retired" else "approved",
        last_verified_at=modified,
        source=meta.get("source", ""),
        owner=meta.get("owner", ""),
        sha256=hashlib.sha256(raw).hexdigest(),
        body=body,
    )


def load_all(root: Path) -> tuple[list[Document], list[str]]:
    """Kembalikan (dokumen valid, daftar galat). Berkas rusak tidak pernah ikut diindeks."""
    docs: list[Document] = []
    errors: list[str] = []
    for path in sorted(root.rglob("*.md")) if root.is_dir() else []:
        if is_excluded_path(path, root):
            continue
        try:
            docs.append(parse_document(path, root))
        except (KnowledgeError, UnicodeDecodeError) as exc:
            errors.append(f"{path.name}: {exc}")
    return docs, errors
