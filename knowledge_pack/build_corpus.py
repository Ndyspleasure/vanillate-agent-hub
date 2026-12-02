"""Ekspor kumpulan artikel ke format Customer Service Hub dan JSONL."""

from __future__ import annotations

import argparse
import datetime
import json
import re
from pathlib import Path
from urllib.parse import urlsplit


ROOT = Path(__file__).resolve().parent
REVISION_DATE = datetime.date(2026, 12, 2)
MAX_CHUNK_CHARS = 1500
FIELDS = {"id", "title", "questions", "answer", "sources"}
SOURCE_HOSTS = {
    "github.com", "discord.com", "discord.gg", "support.discord.com",
    "discordstatus.com", "dis.gd", "vanillate.id", "www.vanillate.id",
    "top.gg", "safety.discord.com", "docs.discord.com", "support-dev.discord.com",
    "support-apps.discord.com", "www.discordstatus.com",
}


def render_body(entry: dict) -> str:
    questions = "\n".join(f"- {question}" for question in entry["questions"])
    return f"{entry['answer']}\n\nPertanyaan terkait\n{questions}\n"


def validate(entry: dict, category: str, seen: set[str]) -> dict:
    if set(entry) != FIELDS:
        raise ValueError(f"Berkas {category} memuat entri dengan struktur kolom yang keliru")
    entry_id = entry["id"]
    if not isinstance(entry_id, str) or not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)+", entry_id):
        raise ValueError(f"ID tidak valid: {entry_id!r}")
    if entry_id in seen:
        raise ValueError(f"ID ganda: {entry_id}")
    seen.add(entry_id)

    for key in ("title", "answer"):
        if not isinstance(entry[key], str) or not entry[key].strip():
            raise ValueError(f"{entry_id}: {key} wajib diisi")
    if "\n" in entry["title"] or re.search(r"^#{1,4}\s", entry["answer"], re.M):
        raise ValueError(f"{entry_id}: pertahankan satu artikel dalam satu chunk")

    questions = entry["questions"]
    if not isinstance(questions, list) or any(not isinstance(q, str) or not q.strip() or "\n" in q for q in questions):
        raise ValueError(f"{entry_id}: pertanyaan harus berupa daftar teks satu baris")
    if len({question.strip().casefold() for question in questions}) < 2:
        raise ValueError(f"{entry_id}: butuh minimal dua pertanyaan berbeda")

    sources = entry["sources"]
    if not isinstance(sources, list) or not sources:
        raise ValueError(f"{entry_id}: sumber wajib diisi")
    for source in sources:
        url = urlsplit(source)
        if url.scheme != "https" or url.hostname not in SOURCE_HOSTS or url.username or any(c.isspace() for c in source):
            raise ValueError(f"{entry_id}: sumber di luar daftar host resmi: {source}")

    if len(render_body(entry).strip()) > MAX_CHUNK_CHARS:
        raise ValueError(f"{entry_id}: isi dan pertanyaan melampaui {MAX_CHUNK_CHARS} karakter")
    return entry | {
        "category": category,
        "language": "id",
        "status": "draft",
        "source_checked_at": REVISION_DATE.isoformat(),
    }


def export(output: Path) -> None:
    if output.exists() and (not output.is_dir() or any(output.iterdir())):
        raise SystemExit("Pilih direktori keluaran kosong agar dokumen yang sudah ditinjau tidak tertimpa.")

    seen: set[str] = set()
    entries = []
    for path in sorted((ROOT / "entries").glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, list) or any(not isinstance(entry, dict) for entry in data):
            raise ValueError(f"{path.name}: butuh array objek JSON")
        entries.extend(validate(entry, path.stem, seen) for entry in data)
    if not entries:
        raise ValueError("Tidak ada artikel untuk diekspor")

    markdown = output / "markdown"
    markdown.mkdir(parents=True, exist_ok=True)
    for entry in entries:
        metadata = {
            "title": entry["title"],
            "status": "draft",
            "last_verified_at": "",
            "source": entry["sources"][0],
            "owner": "Vanillate Studio",
        }
        front = "\n".join(f"{key}: {value}" for key, value in metadata.items())
        path = markdown / f"{entry['id']}.md"
        path.write_text(f"---\n{front}\n---\n\n{render_body(entry)}", encoding="utf-8")

    corpus = "".join(json.dumps(entry, ensure_ascii=False) + "\n" for entry in entries)
    (output / "vanillate-knowledge.jsonl").write_text(corpus, encoding="utf-8")
    print(f"{len(entries)} artikel Markdown draft dan {len(entries)} baris JSONL diekspor.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    export(parser.parse_args().output)
