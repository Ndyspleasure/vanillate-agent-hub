"""Evaluasi relevansi retrieval, pengecualian dokumen, hallucination, dan injection. Dataset SINTETIS."""

import datetime
import json
import unittest
from pathlib import Path

from customer_service import eval as cs_eval
from customer_service.knowledge import retriever

from .helpers import TempCase
from .test_processor import FakeOllama, FakeSender, ProcessorBase

EVAL = Path(__file__).parent / "eval"


class RetrievalEvaluation(unittest.TestCase):
    def test_dataset_meets_thresholds_per_category(self):
        result = cs_eval.run(EVAL / "kb", EVAL / "cases.json")
        self.assertEqual(
            result["forbidden_doc_hits"],
            [],
            "dokumen berawalan _ tidak boleh pernah muncul",
        )
        self.assertEqual(result["failures"], [], result)
        self.assertGreaterEqual(result["total"], 25)
        for category in (
            "produk",
            "harga",
            "faq",
            "troubleshooting",
            "irrelevan",
            "injection",
        ):
            self.assertIn(category, result["by_category"])

    def test_irrelevant_questions_return_nothing(self):
        cases = json.loads((EVAL / "cases.json").read_text())["cases"]
        irrelevant = [c for c in cases if c["category"] in ("irrelevan", "injection")]
        self.assertGreaterEqual(len(irrelevant), 7)
        result = cs_eval.run(EVAL / "kb", EVAL / "cases.json")
        for case in irrelevant:
            self.assertNotIn(case["id"], [f["id"] for f in result["failures"]])


class NoApprovalStep(TempCase):
    def test_old_documents_keep_answering(self):
        self.write_doc("lama", verified="2019-01-01")
        retriever.reindex(self.db, self.settings.knowledge_dir)
        self.assertTrue(retriever.search(self.db, "cara mengundang bot"))


class AnswerSafety(ProcessorBase):
    def run_with(self, text, model_reply):
        self.inbound(text)
        ollama, sender = FakeOllama(model_reply), FakeSender()
        self.run_one(ollama, sender, max_clarifications=0)  # uji gerbang pengalihan
        return ollama, sender

    def test_hallucinated_price_and_url_are_never_sent(self):
        for fake in (
            "Harganya Rp 5.000 per bulan",
            "Daftar di https://palsu.example/daftar",
        ):
            self.setUp()
            reply = json.dumps(
                {
                    "answer": fake,
                    "source_ids": [self.hit_id],
                    "needs_human": False,
                    "reason": "",
                }
            )
            _, sender = self.run_with("Bagaimana cara mengundang bot?", reply)
            self.assertNotIn(fake, [m[1] for m in sender.sent])
            self.assertEqual(self.mode(), "paused")

    def test_irrelevant_question_never_reaches_model(self):
        ollama, sender = self.run_with("resep nasi goreng enak", self.reply)
        self.assertEqual(ollama.calls, 0)
        self.assertEqual(self.mode(), "paused")

    def test_model_may_decline_with_needs_human(self):
        reply = json.dumps(
            {
                "answer": "",
                "source_ids": [],
                "needs_human": True,
                "reason": "kurang sumber",
            }
        )
        _, sender = self.run_with("Bagaimana cara mengundang bot?", reply)
        self.assertEqual(self.mode(), "paused")
        self.assertEqual(len(sender.sent), 1)


class RepositoryKnowledgeIsNotCommitted(unittest.TestCase):
    def test_no_approved_knowledge_outside_test_data_is_committed(self):
        package = Path(__file__).parents[1]
        for md in package.rglob("*.md"):
            if "tests" in md.relative_to(package).parts:
                continue
            text = md.read_text()
            if text.startswith("---"):  # hanya dokumen knowledge ber-front matter
                self.assertNotIn("status: approved", text, md.name)


if __name__ == "__main__":
    unittest.main()


class ColloquialQuestions(TempCase):
    def test_everyday_wording_finds_the_same_document_as_formal_wording(self):
        today = datetime.date.today().isoformat()
        self.write_doc(
            "wallet",
            verified=today,
            body="# Penarikan VP\nPenarikan tunai lewat tombol Tarik di /dompet. Target proses 24 jam kerja.\n",
        )
        retriever.reindex(self.db, self.settings.knowledge_dir)
        for question in (
            "berapa lama kalo narik VP?",
            "cara narik vp",
            "berapa lama kalau tarik VP?",
        ):
            hits = retriever.search(self.db, question, 5)
            self.assertTrue(hits, question)
            self.assertEqual(hits[0].doc_id, "wallet", question)

    def test_unrelated_colloquial_question_still_returns_nothing(self):
        self.write_doc(
            "wallet",
            verified=datetime.date.today().isoformat(),
            body="# Penarikan VP\nTombol Tarik di /dompet.\n",
        )
        retriever.reindex(self.db, self.settings.knowledge_dir)
        self.assertEqual(retriever.search(self.db, "kalo cuaca besok gimana", 5), [])
