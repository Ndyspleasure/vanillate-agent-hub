"""Uji paket pada retriever bawaan Customer Service tanpa mengubah data lokalnya."""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hub-root", required=True, type=Path)
    parser.add_argument("--markdown", required=True, type=Path)
    parser.add_argument("--cases", type=Path, default=Path(__file__).with_name("cases.json"))
    args = parser.parse_args()

    hub_root = args.hub_root.resolve()
    if not (hub_root / "customer_service" / "eval.py").is_file():
        parser.error("--hub-root harus menunjuk checkout vanillate-agent-hub yang memuat Customer Service")
    sys.path.insert(0, str(hub_root))
    from customer_service.eval import run
    from customer_service.knowledge import retriever
    from customer_service.knowledge.loader import load_all
    from customer_service.storage.database import Database

    documents, errors = load_all(args.markdown)
    if errors or not documents:
        parser.error(f"Paket tidak dapat dibaca: {errors or 'tidak ada Markdown'}")
    if any(document.status != "draft" for document in documents):
        parser.error("Gunakan paket ekspor draft untuk uji terisolasi ini")

    with tempfile.TemporaryDirectory(prefix="vanillate-kb-eval-") as tmp:
        root = Path(tmp)
        db = Database(root / "draft.sqlite3")
        db.initialize()
        draft_stats = retriever.reindex(db, args.markdown)
        if draft_stats["indexed"] or draft_stats["errors"]:
            raise RuntimeError(f"Dokumen draft ikut terindeks atau gagal dimuat: {draft_stats}")

        kb = root / "kb"
        kb.mkdir()
        for document in documents:
            raw = (args.markdown / document.path).read_text(encoding="utf-8")
            staged = raw.replace("\nstatus: draft\n", "\nstatus: approved\n", 1)
            staged = staged.replace("\nlast_verified_at: \n", "\nlast_verified_at: {{FRESH}}\n", 1)
            (kb / f"{document.doc_id}.md").write_text(staged, encoding="utf-8")
        result = run(kb, args.cases)

    summary = {"draft_documents_validated": len(documents), "draft_documents_indexed": 0} | result
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return int(bool(result["failures"] or result["forbidden_doc_hits"]))


if __name__ == "__main__":
    sys.exit(main())
