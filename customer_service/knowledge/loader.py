from __future__ import annotations

import datetime
import hashlib
import re
from dataclasses import dataclass
from pathlib import Path

STATUSES = ("draft", "approved", "retired")
_FRONT = re.compile(r"\A---\s*\n(.*?)\n---\s*\n?", re.S)


@dataclass(frozen=True)
class Document:
    path: str
    doc_id: str
    title: str
    status: str
    last_verified_at: str
    source: str
    owner: str
    sha256: str
    body: str


class KnowledgeError(ValueError):
    pass


def parse_document(path: Path, root: Path) -> Document:
    raw = path.read_bytes()
    text = raw.decode("utf-8")
    match = _FRONT.match(text)
    if not match:
        raise KnowledgeError(f"{path.name}: front matter tidak ditemukan")
    meta: dict[str, str] = {}
    for line in match.group(1).splitlines():
        if ":" in line and not line.lstrip().startswith("#"):
            key, _, value = line.partition(":")
            meta[key.strip()] = value.strip().strip('"').strip("'")
    status = meta.get("status", "draft")
    if status not in STATUSES:
        raise KnowledgeError(f"{path.name}: status '{status}' tidak valid")
    if not meta.get("title"):
        raise KnowledgeError(f"{path.name}: title wajib")
    if status == "approved":
        try:
            datetime.date.fromisoformat(meta.get("last_verified_at", ""))
        except ValueError as exc:
            raise KnowledgeError(
                f"{path.name}: dokumen approved wajib punya last_verified_at format YYYY-MM-DD"
            ) from exc
    return Document(
        path=path.relative_to(root).as_posix(),
        doc_id=path.stem,
        title=meta["title"],
        status=status,
        last_verified_at=meta.get("last_verified_at", ""),
        source=meta.get("source", ""),
        owner=meta.get("owner", ""),
        sha256=hashlib.sha256(raw).hexdigest(),
        body=text[match.end() :],
    )


def load_all(root: Path) -> tuple[list[Document], list[str]]:
    """Kembalikan (dokumen valid, daftar galat). Berkas rusak tidak pernah ikut diindeks."""
    docs: list[Document] = []
    errors: list[str] = []
    for path in sorted(root.rglob("*.md")) if root.is_dir() else []:
        try:
            docs.append(parse_document(path, root))
        except (KnowledgeError, UnicodeDecodeError) as exc:
            errors.append(str(exc))
    return docs, errors
