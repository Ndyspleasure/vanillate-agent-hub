from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from ..storage.database import Database, now
from .chunker import chunk_markdown
from .loader import load_all

_STOP = set(
    "yang dan di ke dari untuk dengan atau ini itu ada apa apakah bagaimana gimana bisa saya aku kamu "
    "kak min admin mau ingin tanya nanya dong ya nih sih kah the and for how what can does".split()
)


@dataclass(frozen=True)
class Hit:
    chunk_id: str
    doc_id: str
    heading: str
    body: str
    last_verified_at: str
    source: str


def reindex(db: Database, root: Path) -> dict:
    """Indeks ulang dokumen approved yang berubah; hapus yang tidak lagi approved."""
    docs, errors = load_all(root)
    approved = {d.path: d for d in docs if d.status == "approved"}
    stats = {"indexed": 0, "unchanged": 0, "removed": 0, "errors": errors}
    with db.transaction() as conn:
        existing = {
            r["path"]: r
            for r in conn.execute("SELECT path, doc_id, sha256 FROM knowledge_docs")
        }
        for path, row in existing.items():
            if path not in approved:
                _drop(conn, row["doc_id"])
                stats["removed"] += 1
        for path, doc in approved.items():
            old = existing.get(path)
            if old and old["sha256"] == doc.sha256:
                stats["unchanged"] += 1
                continue
            if old:
                _drop(conn, old["doc_id"])
            conn.execute(
                "INSERT INTO knowledge_docs(path,doc_id,title,status,last_verified_at,source,owner,sha256,indexed_at)"
                " VALUES (?,?,?,?,?,?,?,?,?)",
                (
                    doc.path,
                    doc.doc_id,
                    doc.title,
                    doc.status,
                    doc.last_verified_at,
                    doc.source,
                    doc.owner,
                    doc.sha256,
                    now(),
                ),
            )
            for chunk in chunk_markdown(doc.doc_id, doc.title, doc.body):
                conn.execute(
                    "INSERT INTO knowledge_chunks(chunk_id,doc_id,heading,body,last_verified_at) VALUES (?,?,?,?,?)",
                    (
                        chunk.chunk_id,
                        doc.doc_id,
                        chunk.heading,
                        chunk.body,
                        doc.last_verified_at,
                    ),
                )
                conn.execute(
                    "INSERT INTO chunks_fts(chunk_id,heading,body) VALUES (?,?,?)",
                    (chunk.chunk_id, chunk.heading, chunk.body),
                )
            stats["indexed"] += 1
        if not errors:
            db.checkpoint_set(conn, "knowledge_indexed_at", str(now()))
    return stats


def _drop(conn, doc_id: str) -> None:
    conn.execute(
        "DELETE FROM chunks_fts WHERE chunk_id IN (SELECT chunk_id FROM knowledge_chunks WHERE doc_id=?)",
        (doc_id,),
    )
    conn.execute(
        "DELETE FROM knowledge_docs WHERE doc_id=?", (doc_id,)
    )  # chunks ikut via CASCADE


def build_query(text: str) -> str | None:
    words = [w for w in re.findall(r"[a-z0-9]{3,}", text.lower()) if w not in _STOP]
    unique = list(dict.fromkeys(words))[:12]
    return " OR ".join(f'"{w}"' for w in unique) if unique else None


def search(db: Database, text: str, limit: int = 5) -> list[Hit]:
    query = build_query(text)
    if not query:
        return []
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT c.chunk_id, c.doc_id, c.heading, c.body, c.last_verified_at, d.source "
            "FROM chunks_fts f JOIN knowledge_chunks c ON c.chunk_id=f.chunk_id "
            "JOIN knowledge_docs d ON d.doc_id=c.doc_id "
            "WHERE chunks_fts MATCH ? AND d.status='approved' ORDER BY bm25(chunks_fts, 0, 3.0, 1.0) LIMIT ?",
            (query, limit),
        ).fetchall()
    return [
        Hit(
            r["chunk_id"],
            r["doc_id"],
            r["heading"],
            r["body"],
            r["last_verified_at"] or "",
            r["source"] or "",
        )
        for r in rows
    ]
