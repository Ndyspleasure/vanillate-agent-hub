import unittest
from pathlib import Path

from customer_service.knowledge import retriever
from customer_service.knowledge.loader import load_all
from customer_service.ai.response_schema import BadModelOutput, parse_and_validate

from .helpers import TempCase


class KnowledgeTests(TempCase):
    def test_every_document_is_active_without_any_approval_step(self):
        self.write_doc("aktif")
        self.write_doc(
            "konsep", status="draft", verified="", body="# Cuti\nlibur nasional tutup\n"
        )
        stats = retriever.reindex(self.db, self.settings.knowledge_dir)
        self.assertEqual(stats["indexed"], 2)  # status draft diabaikan
        self.assertTrue(retriever.search(self.db, "cara mengundang bot"))
        self.assertTrue(retriever.search(self.db, "libur nasional"))

    def test_front_matter_is_optional_and_title_falls_back_to_heading(self):
        d = self.settings.knowledge_dir
        d.mkdir(parents=True, exist_ok=True)
        (d / "tanpa-header.md").write_text(
            "# Jam layanan\nLayanan buka setiap hari pukul 09.00.\n"
        )
        docs, errors = load_all(d)
        self.assertEqual(errors, [])
        self.assertEqual((docs[0].title, docs[0].status), ("Jam layanan", "approved"))
        retriever.reindex(self.db, d)
        self.assertTrue(retriever.search(self.db, "jam layanan buka"))

    def test_underscore_files_and_folders_and_retired_are_never_used(self):
        d = self.settings.knowledge_dir
        (d / "_contoh").mkdir(parents=True, exist_ok=True)
        (d / "_catatan.md").write_text("# Pribadi\nrahasia internal mitra\n")
        (d / "_contoh" / "isian.md").write_text("# Isian\n[ISI HARGA DI SINI]\n")
        self.write_doc("aktif")
        self.write_doc("lama", status="retired", body="# Lama\npromo kedaluwarsa\n")
        stats = retriever.reindex(self.db, d)
        self.assertEqual(stats["indexed"], 1)
        for q in ("rahasia internal mitra", "isi harga di sini", "promo kedaluwarsa"):
            self.assertEqual(retriever.search(self.db, q), [], q)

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

    def test_old_or_garbled_dates_never_block_a_document(self):
        self.write_doc("tua", verified="2019-01-01")
        self.write_doc("rusak", verified="kemarin", body="# Lain\nlangganan bulanan\n")
        docs, errors = load_all(self.settings.knowledge_dir)
        self.assertEqual((len(docs), errors), (2, []))
        retriever.reindex(self.db, self.settings.knowledge_dir)
        self.assertTrue(retriever.search(self.db, "cara mengundang bot"))

    def test_setup_keeps_placeholder_templates_inactive(self):
        from customer_service.setup_local import run_setup

        data = self.settings.knowledge_dir.parent
        run_setup(data, Path(__file__).parents[1])
        docs, _ = load_all(self.settings.knowledge_dir)
        self.assertEqual(docs, [])  # semua template ada di _contoh
        self.assertEqual(
            len(list((self.settings.knowledge_dir / "_contoh").glob("*.md"))), 8
        )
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
