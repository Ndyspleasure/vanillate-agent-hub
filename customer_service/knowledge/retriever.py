from __future__ import annotations

import datetime
import re
from dataclasses import dataclass
from pathlib import Path

from ..storage.database import Database, now
from .chunker import chunk_markdown
from .loader import load_all

_STOP = set(
    "yang dan di ke dari untuk dengan atau ini itu ada apa apakah bagaimana gimana bisa saya aku kamu "
    "berapa kalo kalau dulu aja saja banget deh kok kak kalian kami anda min admin mau ingin tanya nanya tanyakan dong ya nih sih kah the and for how what can does halo hai selamat pagi siang sore malam terima kasih makasih tolong mohon boleh gan sis om".split()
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
                    "INSERT INTO chunks_fts(chunk_id,heading,body,stems) VALUES (?,?,?,?)",
                    (
                        chunk.chunk_id,
                        chunk.heading,
                        chunk.body,
                        stem_text(f"{chunk.heading} {chunk.body}"),
                    ),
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


GENERIC = {
    "bot",
    "vanillate",
    "layanan",
    "fitur",
    "produk",
    "aplikasi",
    "cara",
}  # kata umum, bobot rendah
SYNONYMS = {
    "harga": ["biaya", "tarif", "bayar"],
    "biaya": ["harga", "tarif"],
    "tarif": ["harga", "biaya"],
    "undang": ["invite", "tambah"],
    "invite": ["undang"],
    "error": ["galat", "gagal", "masalah"],
    "gagal": ["error", "masalah"],
    "langganan": ["paket", "berlangganan"],
    "batal": ["berhenti", "stop"],
    "kontak": ["hubungi", "admin"],
    "tarik": ["penarikan", "cairkan", "pencairan", "withdraw"],
    "cair": ["tarik", "pencairan"],
    "tuker": ["tukar", "transfer"],
}
# Bahasa percakapan WhatsApp ke bentuk baku yang dipakai dokumen ("narik VP" = "tarik VP").
COLLOQUIAL = {
    "narik": "tarik",
    "narikk": "tarik",
    "cairin": "cair",
    "ngundang": "undang",
    "ngundangin": "undang",
    "nambahin": "tambah",
    "ngatur": "atur",
    "daftarin": "daftar",
}
MIN_COVERAGE = 0.4
_PREFIXES = (
    "meng",
    "meny",
    "mem",
    "men",
    "me",
    "peng",
    "pem",
    "pen",
    "pe",
    "ber",
    "ter",
    "di",
    "ke",
    "se",
)
_SUFFIXES = ("kan", "nya", "lah", "kah", "an", "i")


def stem(word: str) -> str:
    """Pengakar ringan, konservatif. Cukup untuk mencocokkan 'mengundang' dengan 'undang'."""
    for suffix in _SUFFIXES:
        if word.endswith(suffix) and len(word) - len(suffix) >= 4:
            word = word[: -len(suffix)]
            break
    for prefix in _PREFIXES:
        minimum = (
            5 if len(prefix) <= 2 else 4
        )  # awalan pendek rawan memotong kata dasar ("server")
        if word.startswith(prefix) and len(word) - len(prefix) >= minimum:
            return word[len(prefix) :]
    return word


def stem_text(text: str) -> str:
    return " ".join(stem(w) for w in re.findall(r"[a-z0-9]{3,}", text.lower()))


def query_terms(text: str) -> list[str]:
    words = [w for w in re.findall(r"[a-z0-9]{3,}", text.lower()) if w not in _STOP]
    words = [COLLOQUIAL.get(w, w) for w in words]
    return list(dict.fromkeys(stem(w) for w in words))[:12]


def build_query(text: str) -> str | None:
    variants: list[str] = []
    for term in query_terms(text):
        variants.append(term)
        variants.extend(stem(v) for v in SYNONYMS.get(term, []))
    variants = list(dict.fromkeys(variants))
    return " OR ".join(f'"{v}"*' for v in variants) if variants else None


def _coverage(terms: list[str], tokens: set[str]) -> tuple[float, bool]:
    """Bobot istilah query yang muncul di chunk, dan apakah ada istilah non-umum yang cocok."""
    total = matched = 0.0
    specific = False
    for term in terms:
        weight = 0.3 if term in GENERIC else 1.0
        total += weight
        options = [term] + [stem(v) for v in SYNONYMS.get(term, [])]
        if any(tok.startswith(o) for o in options for tok in tokens):
            matched += weight
            specific = specific or term not in GENERIC
    return (matched / total if total else 0.0), specific


def _cutoff(max_age_days: int | None) -> str | None:
    if not max_age_days:
        return None
    return (datetime.date.today() - datetime.timedelta(days=max_age_days)).isoformat()


def search(
    db: Database, text: str, limit: int = 5, max_age_days: int | None = None
) -> list[Hit]:
    """FTS5 untuk kandidat, lalu saring dengan cakupan istilah. Dokumen usang tidak dipakai."""
    query = build_query(text)
    terms = query_terms(text)
    if not query:
        return []
    cutoff = _cutoff(max_age_days)
    sql = (
        "SELECT c.chunk_id, c.doc_id, c.heading, c.body, c.last_verified_at, d.source "
        "FROM chunks_fts f JOIN knowledge_chunks c ON c.chunk_id=f.chunk_id "
        "JOIN knowledge_docs d ON d.doc_id=c.doc_id "
        "WHERE chunks_fts MATCH ? AND d.status='approved' "
        + ("AND d.last_verified_at>=? " if cutoff else "")
        + "ORDER BY bm25(chunks_fts, 0, 3.0, 1.0, 1.0) LIMIT 30"
    )
    params = (query, cutoff) if cutoff else (query,)
    with db.connect() as conn:
        rows = conn.execute(sql, params).fetchall()
    scored = []
    for rank, r in enumerate(rows):
        raw = f"{r['heading']} {r['body']}"
        tokens = set(re.findall(r"[a-z0-9]+", raw.lower())) | set(
            stem_text(raw).split()
        )
        coverage, specific = _coverage(terms, tokens)
        if coverage >= MIN_COVERAGE and (specific or all(t in GENERIC for t in terms)):
            scored.append((-coverage, rank, r))
    scored.sort(key=lambda x: (x[0], x[1]))
    return [
        Hit(
            r["chunk_id"],
            r["doc_id"],
            r["heading"],
            r["body"],
            r["last_verified_at"] or "",
            r["source"] or "",
        )
        for _, _, r in scored[:limit]
    ]


def stale_documents(db: Database, max_age_days: int) -> list[str]:
    cutoff = _cutoff(max_age_days)
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT doc_id FROM knowledge_docs WHERE status='approved' AND last_verified_at<?",
            (cutoff,),
        ).fetchall()
    return [r["doc_id"] for r in rows]
