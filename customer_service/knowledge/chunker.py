from __future__ import annotations

import re
from dataclasses import dataclass

_HEADING = re.compile(r"^(#{1,4})\s+(.*\S)\s*$")
MAX_CHUNK_CHARS = 1500


@dataclass(frozen=True)
class Chunk:
    chunk_id: str
    heading: str
    body: str


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:40] or "bagian"


def _split_long(text: str) -> list[str]:
    if len(text) <= MAX_CHUNK_CHARS:
        return [text]
    parts, current = [], ""
    for para in re.split(r"\n\s*\n", text):
        if current and len(current) + len(para) > MAX_CHUNK_CHARS:
            parts.append(current.strip())
            current = ""
        current += para + "\n\n"
    if current.strip():
        parts.append(current.strip())
    return parts


def chunk_markdown(doc_id: str, title: str, body: str) -> list[Chunk]:
    """Pecah per heading. Judul dokumen dipertahankan sebagai awalan heading."""
    sections: list[tuple[str, list[str]]] = [(title, [])]
    for line in body.splitlines():
        match = _HEADING.match(line)
        if match:
            sections.append((f"{title} > {match.group(2)}", []))
        else:
            sections[-1][1].append(line)
    chunks: list[Chunk] = []
    for index, (heading, lines) in enumerate(sections):
        text = "\n".join(lines).strip()
        if not text:
            continue
        for part, piece in enumerate(_split_long(text)):
            chunks.append(
                Chunk(f"{doc_id}#{index}-{_slug(heading)}-{part}", heading, piece)
            )
    return chunks
