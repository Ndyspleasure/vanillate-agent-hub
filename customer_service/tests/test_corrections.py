"""Koreksi sebelum staging: status pengiriman, penghapusan event, dan sanitizer ketat."""

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from customer_service import maintenance, sanitize
from customer_service.queue import reconcile, store
from customer_service.sambungan.client import SendResult

from .helpers import iso, make_payload, to_event
from .test_handover import HandoverBase, HookedSender
from .test_processor import FakeOllama, FakeSender


class DeliveryStatus(HandoverBase):
    def failed_event(self, event_id, message_id):
        p = make_payload("message_failed.json", event_id, message_id)
        return store.ingest_event(self.db, to_event(p))

    def outbound(self):
        return self.table("outbound")[0]

    def test_documented_sent_statuses_are_recorded_as_sent(self):
        for i, status in enumerate(("sent", "delivered", "read", "SENT")):
            self.setUp()
            self.inbound()
            self.run_one(
                FakeOllama(self.reply), FakeSender(SendResult(f"o{i}", status))
            )
            self.assertEqual(self.job()["status"], "sent", status)
            self.assertEqual(self.outbound()["status"], "sent", status)

    def test_api_status_failed_is_not_sent(self):
        self.inbound()
        self.run_one(FakeOllama(self.reply), FakeSender(SendResult("o1", "failed")))
        j = self.job()
        self.assertEqual((j["status"], j["reason"]), ("failed", "send_status_failed"))
        self.assertEqual(self.outbound()["status"], "failed")
        self.assertEqual(self.conv()["attention_reason"], "delivery_failed")
        self.assertEqual([m for m in self.table("messages") if m["origin"] == "ai"], [])

    def test_unknown_or_missing_status_is_never_recorded_as_sent(self):
        for status in ("queued", "pending", "", None, "aneh"):
            self.setUp()
            self.inbound()
            self.run_one(FakeOllama(self.reply), FakeSender(SendResult("o1", status)))
            j = self.job()
            self.assertEqual(
                (j["status"], j["reason"]), ("failed", "send_unconfirmed"), status
            )
            o = self.outbound()
            self.assertEqual(
                (o["status"], o["message_id"]), ("ambiguous", "o1"), status
            )
            self.assertEqual(
                [m["status"] for m in self.table("messages") if m["origin"] == "ai"],
                ["unconfirmed"],
            )

    def test_unconfirmed_blocks_next_reply_and_reconciles_by_message_id(self):
        self.inbound()
        self.run_one(FakeOllama(self.reply), FakeSender(SendResult("o1", "queued")))
        self.inbound("kalau lewat server lain, bagaimana mengundang bot?")
        sender = FakeSender()
        self.run_one(FakeOllama(self.reply), sender)
        self.assertEqual(
            (sender.sent, self.job(2)["reason"]), ([], "pending_reconciliation")
        )

        def history(status):
            class H:
                def history(self, **_):
                    return iter(
                        [
                            {
                                "id": "o1",
                                "direction": "OUTBOUND",
                                "sender_type": "business",
                                "status": status,
                                "content": "x",
                                "timestamp": iso(),
                            }
                        ]
                    )

            return H()

        # riwayat menyatakan gagal: tetap gagal, admin ditandai
        self.assertEqual(
            reconcile.reconcile_ambiguous(self.db, history("FAILED"))["failed"], 1
        )
        self.assertEqual(
            (self.job()["status"], self.outbound()["status"]), ("failed", "failed")
        )
        self.assertEqual(self.conv()["attention_reason"], "delivery_failed")

    def test_unconfirmed_resolves_to_sent_only_when_history_proves_it(self):
        self.inbound()
        self.run_one(FakeOllama(self.reply), FakeSender(SendResult("o1", "queued")))

        class Delivered:
            def history(self, **_):
                return iter(
                    [
                        {
                            "id": "o1",
                            "direction": "OUTBOUND",
                            "sender_type": "business",
                            "status": "DELIVERED",
                            "content": "x",
                            "timestamp": iso(),
                        }
                    ]
                )

        class Unknown:
            def history(self, **_):
                return iter([])

        self.assertEqual(
            reconcile.reconcile_ambiguous(self.db, Unknown())["pending"], 1
        )
        self.assertEqual(self.job()["status"], "failed")  # belum terbukti: tidak 'sent'
        self.assertEqual(reconcile.reconcile_ambiguous(self.db, Delivered())["sent"], 1)
        self.assertEqual(self.job()["status"], "sent")

    def test_message_failed_arrives_before_api_response(self):
        self.inbound()

        def early():
            self.assertEqual(self.failed_event("f1", "out_F"), "recorded")

        sender = HookedSender(early, SendResult("out_F", "sent"))
        self.run_one(FakeOllama(self.reply), sender)
        j = self.job()
        self.assertEqual((j["status"], j["reason"]), ("failed", "delivery_failed"))
        self.assertEqual(self.outbound()["status"], "failed")
        self.assertEqual(self.outbound()["message_id"], "out_F")
        self.assertEqual(
            [m["status"] for m in self.table("messages") if m["message_id"] == "out_F"],
            ["failed"],
        )
        self.assertEqual(self.conv()["attention_reason"], "delivery_failed")
        self.assertNotIn("sent", [r["status"] for r in self.table("jobs")])

    def test_message_failed_arrives_after_api_response(self):
        self.inbound()
        self.run_one(FakeOllama(self.reply), FakeSender(SendResult("out_A", "sent")))
        self.assertEqual(
            (self.job()["status"], self.outbound()["status"]), ("sent", "sent")
        )
        self.failed_event("f2", "out_A")
        self.assertEqual(
            (self.job()["status"], self.job()["reason"]), ("failed", "delivery_failed")
        )
        self.assertEqual(self.outbound()["status"], "failed")
        self.assertEqual(self.conv()["attention_reason"], "delivery_failed")

    def test_failed_status_is_not_overwritten_by_late_or_reordered_events(self):
        self.inbound()
        self.run_one(FakeOllama(self.reply), FakeSender(SendResult("out_A", "sent")))
        self.failed_event("f3", "out_A")
        store.ingest_event(
            self.db,
            to_event(
                make_payload(
                    "message_sent_business_app.json", "late1", "out_A", content="x"
                )
            ),
        )
        delivered = make_payload("message_failed.json", "late2", "out_A")
        delivered["event_type"] = "message.delivered"
        store.ingest_event(self.db, to_event(delivered))
        read = make_payload("message_failed.json", "late3", "out_A")
        read["event_type"] = "message.read"
        store.ingest_event(self.db, to_event(read))
        self.assertEqual(
            [m["status"] for m in self.table("messages") if m["message_id"] == "out_A"],
            ["failed"],
        )
        self.assertEqual(
            (self.job()["status"], self.outbound()["status"]), ("failed", "failed")
        )

    def test_failed_event_for_unrelated_message_does_not_touch_jobs(self):
        self.inbound()
        self.run_one(FakeOllama(self.reply), FakeSender(SendResult("out_A", "sent")))
        self.failed_event("f4", "admin_msg_x")
        self.assertEqual(
            (self.job()["status"], self.outbound()["status"]), ("sent", "sent")
        )


class CustomerDeletion(HandoverBase):
    def event(self, name, event_id, message_id, customer="cust_synthetic_1", **data):
        p = make_payload(name, event_id, message_id, customer_id=customer, **data)
        return store.ingest_event(self.db, to_event(p))

    def events(self, customer):
        with self.db.connect() as c:
            return c.execute(
                "SELECT COUNT(*) n FROM webhook_events WHERE customer_id=?", (customer,)
            ).fetchone()["n"]

    def test_schema_links_events_to_customer(self):
        with self.db.connect() as c:
            cols = {
                r["name"]: r for r in c.execute("PRAGMA table_info(webhook_events)")
            }
        self.assertIn("customer_id", cols)
        self.assertEqual(cols["customer_id"]["notnull"], 1)

    def test_delete_removes_every_event_of_the_customer_and_only_theirs(self):
        self.event("message_received.json", "e1", "m1")  # menghasilkan pesan
        self.event(
            "message_received.json", "e2", "m2", channel="instagram"
        )  # diabaikan, tanpa pesan
        self.event(
            "message_failed.json", "e3", "orphan_failed"
        )  # gagal, pesan tidak dikenal
        delivered = make_payload("message_failed.json", "e4", "unknown_msg")
        delivered["event_type"] = "message.delivered"
        store.ingest_event(self.db, to_event(delivered))  # tanpa pesan terkait
        self.event("message_sent_business_app.json", "e5", "adm1")
        self.event("message_received.json", "o1", "om1", customer="cust_other")
        self.assertEqual(
            (self.events("cust_synthetic_1"), self.events("cust_other")), (5, 1)
        )
        with self.db.connect() as c:
            self.assertEqual(
                c.execute("SELECT COUNT(*) n FROM failed_messages").fetchone()["n"], 1
            )
        result = maintenance.delete_customer(self.db, "cust_synthetic_1", "admin:cli")
        self.assertEqual(result["deleted_events"], 5)
        self.assertEqual(
            (self.events("cust_synthetic_1"), self.events("cust_other")), (0, 1)
        )
        with self.db.connect() as c:
            self.assertEqual(
                c.execute("SELECT COUNT(*) n FROM failed_messages").fetchone()["n"], 0
            )
            self.assertEqual(
                c.execute(
                    "SELECT COUNT(*) n FROM messages WHERE customer_id='cust_other'"
                ).fetchone()["n"],
                1,
            )

    def test_delete_works_for_customer_with_only_ignored_events_and_no_conversation(
        self,
    ):
        self.event("message_received.json", "e1", "m1", channel="instagram")
        with self.db.connect() as c:
            self.assertEqual(
                c.execute("SELECT COUNT(*) n FROM conversations").fetchone()["n"], 0
            )
        self.assertEqual(
            maintenance.delete_customer(self.db, "cust_synthetic_1", "admin:cli")[
                "deleted_events"
            ],
            1,
        )
        self.assertEqual(self.events("cust_synthetic_1"), 0)

    def test_duplicate_deliveries_do_not_leave_residue(self):
        self.event("message_received.json", "e1", "m1")
        self.assertEqual(self.event("message_received.json", "e1", "m1"), "duplicate")
        maintenance.delete_customer(self.db, "cust_synthetic_1", "admin:cli")
        with self.db.connect() as c:
            self.assertEqual(
                c.execute("SELECT COUNT(*) n FROM webhook_events").fetchone()["n"], 0
            )


class StrictSanitizer(unittest.TestCase):
    def payload(self, **data):
        base = {
            "event_type": "message.sent",
            "event_id": "evt-REAL-123456",
            "timestamp": "2026-12-02T10:30:00.123Z",
            "data": {
                "message_id": "wamid.TOKEN123456",
                "customer_id": "clx_PRIVATE99",
                "customer_phone": "6281298765432",
                "channel": "whatsapp",
                "direction": "outbound",
                "message_type": "text",
                "content": "Halo Budi, tagihan Anda 500rb",
                "sender_type": "business_app",
                "status": "sent",
            },
        }
        base["data"].update(data)
        return base

    def test_unknown_enum_values_are_redacted_and_reported(self):
        raw = self.payload(
            status="VIP_Budi_Santoso",
            sender_type="Budi Santoso (CS)",
            message_type="wamid.SECRETTOKEN1",
            channel="whatsapp-budi",
            direction="keluar-6281298765432",
        )
        raw["event_type"] = "message.rahasia_xyz"
        out = sanitize.sanitize_payload(raw)
        text = json.dumps(out)
        for leaked in (
            "VIP_Budi_Santoso",
            "Budi Santoso",
            "SECRETTOKEN1",
            "whatsapp-budi",
            "6281298765432",
            "rahasia_xyz",
        ):
            self.assertNotIn(leaked, text)
        d = out["payload"]["data"]
        for key in ("status", "sender_type", "message_type", "channel", "direction"):
            self.assertEqual(d[key], sanitize.ENUM_REDACTED, key)
        self.assertEqual(out["payload"]["event_type"], sanitize.ENUM_REDACTED)
        self.assertEqual(
            out["redacted_enum_keys"],
            [
                "channel",
                "direction",
                "event_type",
                "message_type",
                "sender_type",
                "status",
            ],
        )
        self.assertEqual(sanitize.assert_clean(raw, text), [])

    def test_known_enum_values_are_kept_case_insensitively(self):
        raw = self.payload(
            status="DELIVERED",
            sender_type="BUSINESS_APP",
            message_type="TEXT",
            direction="OUTBOUND",
        )
        out = sanitize.sanitize_payload(raw)
        d = out["payload"]["data"]
        self.assertEqual(
            (d["status"], d["sender_type"], d["message_type"], d["direction"]),
            ("DELIVERED", "BUSINESS_APP", "TEXT", "OUTBOUND"),
        )
        self.assertEqual(out["redacted_enum_keys"], [])

    def test_personal_data_in_any_field_never_survives(self):
        raw = self.payload(
            profile={"name": "Budi Santoso", "email": "budi@example.com"},
            token="sk_live_ABCDEF123456",
            media_url="https://cdn.example/foto-budi.jpg",
            caption="KTP 3171234567890001",
            contacts=[{"phone": "6281211112222", "name": "Ani"}],
        )
        raw["data"]["6281255556666"] = "nomor sebagai kunci"
        out = sanitize.sanitize_payload(
            raw,
            {
                "Authorization": "Bearer RAHASIA",
                "X-Sambungan-Idempotency-Key": "wamid.TOKEN123456_x",
                "X-Custom": "Budi",
            },
        )
        text = json.dumps(out)
        for leaked in (
            "Budi",
            "budi@example.com",
            "sk_live_ABCDEF123456",
            "foto-budi",
            "3171234567890001",
            "6281211112222",
            "Ani",
            "6281255556666",
            "RAHASIA",
            "wamid.TOKEN123456",
            "6281298765432",
            "clx_PRIVATE99",
        ):
            self.assertNotIn(leaked, text)
        self.assertEqual(sanitize.assert_clean(raw, text), [])
        self.assertTrue(any(k.startswith("key_") for k in out["payload"]["data"]))

    def test_assert_clean_detects_leaked_unknown_enum_and_key(self):
        raw = self.payload(status="VIP_Budi_Santoso")
        self.assertEqual(
            sanitize.assert_clean(raw, '{"status": "VIP_Budi_Santoso"}'), ["status"]
        )
        raw["data"]["6281255556666"] = "x"
        self.assertIn(
            "key:6281255556666", sanitize.assert_clean(raw, '{"6281255556666": 1}')
        )

    def test_cli_reports_redacted_enums_and_output_is_clean(self):
        raw = self.payload(status="VIP_Budi_Santoso")
        with tempfile.TemporaryDirectory() as d:
            src, dst = Path(d) / "in.json", Path(d) / "out.json"
            src.write_text(json.dumps(raw))
            buf = io.StringIO()
            with redirect_stdout(buf):
                self.assertEqual(sanitize.main([str(src), str(dst)]), 0)
            self.assertIn("PERIKSA", buf.getvalue())
            self.assertNotIn("VIP_Budi_Santoso", dst.read_text())

    def test_sanitized_output_remains_parseable(self):
        from customer_service.sambungan.schemas import parse_event

        out = sanitize.sanitize_payload(self.payload())
        p = out["payload"]
        event = parse_event("message.sent", p["event_id"], None, p)
        self.assertEqual(
            (event.sender_type, event.direction), ("business_app", "outbound")
        )


if __name__ == "__main__":
    unittest.main()
