"""Evaluasi retrieval pada knowledge dan kasus tertentu. Bisa dipakai Founder pada knowledge asli.

python -m customer_service.eval --kb data/customer-service/knowledge --cases kasus.json
Berkas kasus: {"forbid_docs": [...], "cases": [{"id","category","question","expect_docs"|"expect_none"}]}
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from collections import defaultdict
from pathlib import Path

from .knowledge import retriever
from .storage.database import Database


def run(kb_dir: Path, cases_path: Path, limit: int = 5) -> dict:
    spec = json.loads(Path(cases_path).read_text(encoding="utf-8"))
    with tempfile.TemporaryDirectory() as tmp:
        kb = Path(tmp) / "kb"
        kb.mkdir()
        for f in Path(kb_dir).glob("*.md"):
            (kb / f.name).write_text(f.read_text(encoding="utf-8"), encoding="utf-8")
        db = Database(Path(tmp) / "eval.sqlite3")
        db.initialize()
        retriever.reindex(db, kb)
        forbid = set(spec.get("forbid_docs", []))
        per_cat: dict[str, list[bool]] = defaultdict(list)
        failures, forbidden_hits = [], []
        for case in spec["cases"]:
            hits = retriever.search(db, case["question"], limit)
            docs = {h.doc_id for h in hits}
            if docs & forbid:
                forbidden_hits.append(case["id"])
            ok = (
                not hits
                if case.get("expect_none")
                else bool(docs & set(case["expect_docs"]))
            )
            per_cat[case["category"]].append(ok)
            if not ok:
                failures.append(
                    {
                        "id": case["id"],
                        "question": case["question"],
                        "got": sorted(docs),
                    }
                )
    wanted = [r for c, rs in per_cat.items() for r in rs]
    return {
        "total": len(wanted),
        "passed": sum(wanted),
        "by_category": {c: f"{sum(r)}/{len(r)}" for c, r in per_cat.items()},
        "failures": failures,
        "forbidden_doc_hits": forbidden_hits,
    }


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="python -m customer_service.eval")
    p.add_argument("--kb", type=Path, required=True)
    p.add_argument("--cases", type=Path, required=True)
    p.add_argument("--min-pass", type=float, default=0.9)
    a = p.parse_args(argv)
    result = run(a.kb, a.cases)
    print(json.dumps(result, indent=2, ensure_ascii=False))
    ok = (
        result["passed"] / max(result["total"], 1) >= a.min_pass
        and not result["forbidden_doc_hits"]
    )
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
