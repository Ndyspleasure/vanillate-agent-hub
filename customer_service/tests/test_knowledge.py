import shutil
import unittest
from pathlib import Path

from customer_service.knowledge import retriever
from customer_service.knowledge.loader import load_all
from customer_service.ai.response_schema import BadModelOutput, parse_and_validate

from .helpers import TempCase


class KnowledgeTests(TempCase):
    def test_only_approved_documents_are_retrievable(self):
        self.write_doc("aktif")
        self.write_doc(
            "konsep", status="draft", body="# Rahasia\nundangan rahasia internal\n"
        )
        stats = retriever.reindex(self.db, self.settings.knowledge_dir)
        self.assertEqual(stats["indexed"], 1)
        self.assertTrue(retriever.search(self.db, "cara mengundang bot"))
        self.assertEqual(retriever.search(self.db, "rahasia internal"), [])

    def test_reindex_on_change_and_retire(self):
        self.write_doc("aktif")
        retriever.reindex(self.db, self.settings.knowledge_dir)
        self.assertEqual(
            retriever.reindex(self.db, self.settings.knowledge_dir)["unchanged"], 1
        )
        self.write_doc("aktif", body="# Baru\nlangkah baru memasang aplikasi\n")
        self.assertEqual(
            retriever.reindex(self.db, self.settings.knowledge_dir)["indexed"], 1
        )
        self.assertEqual(retriever.search(self.db, "mengundang"), [])
        self.assertTrue(retriever.search(self.db, "memasang aplikasi"))
        self.write_doc("aktif", status="retired")
        self.assertEqual(
            retriever.reindex(self.db, self.settings.knowledge_dir)["removed"], 1
        )
        self.assertEqual(retriever.search(self.db, "memasang aplikasi"), [])

    def test_approved_requires_verification_date(self):
        self.write_doc("aktif", verified="")
        docs, errors = load_all(self.settings.knowledge_dir)
        self.assertEqual(docs, [])
        self.assertEqual(len(errors), 1)
        self.assertEqual(
            retriever.reindex(self.db, self.settings.knowledge_dir)["indexed"], 0
        )

    def test_repository_templates_are_all_drafts(self):
        templates = Path(__file__).parents[1] / "knowledge_templates"
        shutil.copytree(templates, self.settings.knowledge_dir)
        docs, errors = load_all(self.settings.knowledge_dir)
        self.assertEqual(errors, [])
        self.assertEqual(len(docs), 8)
        self.assertTrue(all(d.status == "draft" for d in docs))
        self.assertEqual(
            retriever.reindex(self.db, self.settings.knowledge_dir)["indexed"], 0
        )

    def test_answer_validation(self):
        ctx = "Harga paket Rp 25.000 per bulan. Buka https://vanillate.id/invite"
        ok = '{"answer":"Paketnya Rp 25.000 per bulan.","source_ids":["a#1"],"needs_human":false,"reason":"x"}'
        self.assertEqual(parse_and_validate(ok, {"a#1"}, ctx, 500).source_ids, ["a#1"])
        bad = [
            ok.replace("a#1", "zzz"),  # sumber bukan dari retrieval
            ok.replace("25.000", "10.000"),  # harga mengarang
            ok.replace("Paketnya", "Buka https://palsu.com. Paketnya"),  # URL mengarang
            ok.replace('["a#1"]', "[]"),  # tanpa sumber
            "bukan json",
            ok.replace("Paketnya Rp 25.000 per bulan.", "Kirimkan OTP kamu ya"),
        ]
        for raw in bad:
            with self.assertRaises(BadModelOutput, msg=raw):
                parse_and_validate(raw, {"a#1"}, ctx, 500)
        with self.assertRaises(BadModelOutput):
            parse_and_validate(ok, {"a#1"}, ctx, 5)
        human = '{"answer":"","source_ids":[],"needs_human":true,"reason":"tidak ada sumber"}'
        self.assertTrue(parse_and_validate(human, set(), "", 500).needs_human)


if __name__ == "__main__":
    unittest.main()
