"""Koreksi akhir: kontrak status SendResult dan sanitizer berbasis allowlist nama kunci dan header."""

import json
import tempfile
import unittest
from customer_service.ai import rules as ai_rules
from pathlib import Path

import httpx

from customer_service import sanitize
from customer_service.queue import reconcile, store
from customer_service.queue.worker import classify_send
from customer_service.sambungan.client import SambunganClient, SendResult
from customer_service.sambungan.schemas import parse_event

from .helpers import iso, make_payload, to_event
from .test_handover import HandoverBase, HookedSender
from .test_processor import FakeOllama, FakeSender


def client_for(body):
    def handler(request):
        return httpx.Response(200, json=body)

    return SambunganClient(
        "https://api.example.invalid/api/v1/public",
        "KEY",
        "",
        transport=httpx.MockTransport(handler),
    )


class ClientHasNoDefaultStatus(unittest.TestCase):
    def test_missing_null_empty_and_non_string_status_are_never_defaulted_to_sent(self):
        cases = {
            "tanpa field": {"message_id": "m1"},
            "null": {"message_id": "m1", "status": None},
            "kosong": {"message_id": "m1", "status": ""},
            "bukan string": {"message_id": "m1", "status": 200},
        }
        for name, data in cases.items():
            r = client_for({"success": True, "data": data}).send_text("c", "x")
            self.assertNotEqual(r.status, "sent", name)
            self.assertIn(r.status, (None, ""), name)
            self.assertEqual(classify_send(r.status), "unconfirmed", name)

    def test_documented_sent_status_is_passed_through(self):
        r = client_for(
            {"success": True, "data": {"message_id": "m1", "status": "sent"}}
        ).send_text("c", "x")
        self.assertEqual((r.message_id, r.status), ("m1", "sent"))

    def test_classifier_on_initial_response(self):
        self.assertEqual(classify_send("sent"), "sent")
        self.assertEqual(classify_send(" SENT "), "sent")
        for value in (
            "delivered",
            "read",
            "DELIVERED",
            "queued",
            "pending",
            "",
            None,
            "aneh",
        ):
            self.assertEqual(classify_send(value), "unconfirmed", value)
        for value in ("failed", "error", "rejected", "undelivered"):
            self.assertEqual(classify_send(value), "failed", value)


class InitialResponseStatus(HandoverBase):
    def send_with(self, result):
        self.inbound()
        self.run_one(FakeOllama(self.reply), FakeSender(result))

    def test_missing_null_and_empty_status_are_unconfirmed_and_reconciled(self):
        for status in (None, ""):
            self.setUp()
            self.send_with(SendResult("o1", status))
            self.assertEqual(
                (self.job()["status"], self.job()["reason"]),
                ("failed", "send_unconfirmed"),
            )
            self.assertEqual(self.table("outbound")[0]["status"], "ambiguous")
            self.assertNotIn("sent", [j["status"] for j in self.table("jobs")])

    def test_sent_is_accepted_immediately(self):
        self.send_with(SendResult("o1", "sent"))
        self.assertEqual(
            (self.job()["status"], self.table("outbound")[0]["status"]),
            ("sent", "sent"),
        )

    def test_delivered_and_read_in_initial_response_are_not_proof(self):
        for status in ("delivered", "read"):
            self.setUp()
            self.send_with(SendResult("o1", status))
            self.assertEqual(self.job()["reason"], "send_unconfirmed", status)
            self.assertEqual(self.table("outbound")[0]["status"], "ambiguous", status)


class HistoryReconciliation(HandoverBase):
    def unconfirmed(self, status="queued"):
        self.inbound()
        self.run_one(FakeOllama(self.reply), FakeSender(SendResult("o1", status)))

    def history(self, *items):
        class H:
            def history(self, **_):
                return iter(list(items))

        return H()

    def item(self, id="o1", status="DELIVERED", **kw):
        return {
            "id": id,
            "direction": "OUTBOUND",
            "sender_type": "business",
            "content": "x",
            "timestamp": iso(),
            "status": status,
            **kw,
        }

    def test_delivered_and_read_in_history_prove_delivery_when_id_matches(self):
        for status in ("DELIVERED", "READ", "SENT", "delivered"):
            self.setUp()
            self.unconfirmed()
            self.assertEqual(
                reconcile.reconcile_ambiguous(
                    self.db, self.history(self.item(status=status))
                )["sent"],
                1,
                status,
            )
            self.assertEqual(
                (self.job()["status"], self.table("outbound")[0]["status"]),
                ("sent", "sent"),
                status,
            )

    def test_history_with_other_message_id_or_unproven_status_does_not_resolve(self):
        self.unconfirmed()
        for item in (
            self.item(id="lain"),
            self.item(status="PENDING"),
            self.item(status=""),
            self.item(status=None),
        ):
            out = reconcile.reconcile_ambiguous(self.db, self.history(item))
            self.assertEqual((out["sent"], out["pending"]), (0, 1), item)
        self.assertEqual(self.job()["status"], "failed")
        self.assertEqual(self.table("outbound")[0]["status"], "ambiguous")

    def test_content_based_resolution_also_requires_a_proven_status(self):
        self.inbound()
        from customer_service.sambungan.client import Ambiguous

        self.run_one(FakeOllama(self.reply), FakeSender(Ambiguous("timeout")))
        draft = ai_rules.with_disclaimer(
            self.job()["draft"], self.settings.ai_disclaimer
        )  # isi yang benar-benar terkirim
        no_status = {
            "id": "api1",
            "direction": "OUTBOUND",
            "sender_type": "business",
            "content": draft,
            "timestamp": iso(),
        }
        self.assertEqual(
            reconcile.reconcile_ambiguous(self.db, self.history(no_status))["sent"], 0
        )
        self.assertEqual(
            reconcile.reconcile_ambiguous(
                self.db, self.history({**no_status, "status": "FAILED"})
            )["sent"],
            0,
        )
        self.assertEqual(
            reconcile.reconcile_ambiguous(
                self.db, self.history({**no_status, "status": "READ"})
            )["sent"],
            1,
        )

    def test_history_failed_status_ends_as_failed(self):
        self.unconfirmed()
        self.assertEqual(
            reconcile.reconcile_ambiguous(
                self.db, self.history(self.item(status="FAILED"))
            )["failed"],
            1,
        )
        self.assertEqual(self.table("outbound")[0]["status"], "failed")
        self.assertEqual(self.conv()["attention_reason"], "delivery_failed")


class WebhookOrdering(HandoverBase):
    def event(self, name, event_id, message_id, event_type=None):
        p = make_payload(name, event_id, message_id)
        if event_type:
            p["event_type"] = event_type
        return store.ingest_event(self.db, to_event(p))

    def test_failed_before_an_unconfirmed_response_never_becomes_sent(self):
        self.inbound()
        sender = HookedSender(
            lambda: self.event("message_failed.json", "f1", "o1"),
            SendResult("o1", "delivered"),
        )
        self.run_one(FakeOllama(self.reply), sender)
        self.assertEqual(
            (self.job()["status"], self.job()["reason"]), ("failed", "delivery_failed")
        )
        self.assertEqual(self.table("outbound")[0]["status"], "failed")
        self.assertEqual(
            [m["status"] for m in self.table("messages") if m["message_id"] == "o1"],
            ["failed"],
        )

    def test_failed_after_an_unconfirmed_response_then_history_delivered_cannot_flip_it(
        self,
    ):
        self.inbound()
        self.run_one(FakeOllama(self.reply), FakeSender(SendResult("o1", "read")))
        self.event("message_failed.json", "f1", "o1")
        self.assertEqual(
            (self.job()["status"], self.table("outbound")[0]["status"]),
            ("failed", "failed"),
        )

        class H:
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

        reconcile.reconcile_ambiguous(self.db, H())
        self.assertEqual(
            (self.job()["status"], self.table("outbound")[0]["status"]),
            ("failed", "failed"),
        )

    def test_late_and_reordered_events_never_override_failed(self):
        self.inbound()
        self.run_one(FakeOllama(self.reply), FakeSender(SendResult("o1", "sent")))
        self.event(
            "message_failed.json", "d0", "o1", "message.delivered"
        )  # tiba lebih dulu daripada failed
        self.event("message_failed.json", "f1", "o1")
        for i, kind in enumerate(("message.delivered", "message.read", "message.sent")):
            name = (
                "message_sent_business_app.json"
                if kind == "message.sent"
                else "message_failed.json"
            )
            self.event(name, f"late{i}", "o1", kind)
        self.assertEqual(
            [m["status"] for m in self.table("messages") if m["message_id"] == "o1"],
            ["failed"],
        )
        self.assertEqual(
            (self.job()["status"], self.table("outbound")[0]["status"]),
            ("failed", "failed"),
        )

    def test_duplicate_failed_delivery_is_idempotent(self):
        self.inbound()
        self.run_one(FakeOllama(self.reply), FakeSender(SendResult("o1", "sent")))
        self.assertEqual(self.event("message_failed.json", "f1", "o1"), "recorded")
        self.assertEqual(self.event("message_failed.json", "f1", "o1"), "duplicate")
        self.assertEqual(self.job()["status"], "failed")


class KeyAndHeaderAllowlist(unittest.TestCase):
    def raw(self):
        return {
            "event_type": "message.sent",
            "event_id": "evt-1-REALID",
            "timestamp": "2026-12-02T10:30:00.123Z",
            "data": {
                "message_id": "wamid.REAL123",
                "customer_id": "clx_REAL",
                "customer_phone": "6281200001111",
                "channel": "whatsapp",
                "direction": "outbound",
                "message_type": "text",
                "content": "halo",
                "sender_type": "business_app",
                "status": "sent",
                "budi_santoso": "nilai biasa",
                "6281233334444": "nomor sebagai kunci",
                "budi@example.com": "email sebagai kunci",
                "extra": {
                    "ani_wijaya": {"alamat_rumah": "Jl. Mawar 1"},
                    "daftar": [{"rina_putri": 1}, {"customer_id": "clx_X"}],
                },
            },
        }

    HEADERS = {
        "X-Sambungan-Event": "message.sent",
        "X-Sambungan-Signature": "SIG123456",
        "Content-Type": "application/json",
        "X-Budi-Santoso": "Budi",
        "X-User-Email": "budi@example.com",
        "X-Customer-6281233334444": "6281233334444",
        "Cookie": "sid=ABCDEFG",
    }

    def test_unknown_snake_case_keys_phone_and_email_keys_are_pseudonymized_at_every_depth(
        self,
    ):
        out = sanitize.sanitize_payload(self.raw(), self.HEADERS)
        text = json.dumps(out)
        for leaked in (
            "budi_santoso",
            "6281233334444",
            "budi@example.com",
            "ani_wijaya",
            "alamat_rumah",
            "rina_putri",
            "Jl. Mawar",
            "extra",
            "daftar",
        ):
            self.assertNotIn(leaked, text)
        data = out["payload"]["data"]
        self.assertTrue(
            all(k in sanitize.KNOWN_KEYS or k.startswith("key_") for k in data)
        )
        self.assertEqual(sanitize.assert_clean(self.raw(), text, self.HEADERS), [])

    def test_unknown_headers_are_pseudonymized_and_values_hidden(self):
        out = sanitize.sanitize_payload(self.raw(), self.HEADERS)
        names = set(out["headers"])
        text = json.dumps(out["headers"])
        for leaked in (
            "x-budi-santoso",
            "x-user-email",
            "6281233334444",
            "Budi",
            "budi@example.com",
            "ABCDEFG",
            "SIG123456",
        ):
            self.assertNotIn(leaked, text)
        self.assertTrue(any(n.startswith("x-redacted-") for n in names))
        self.assertIn("x-sambungan-event", names)
        self.assertEqual(out["headers"]["x-sambungan-event"], "message.sent")
        self.assertNotIn("cookie", names)
        self.assertNotIn("x-sambungan-signature", names)

    def test_structure_is_preserved_including_nesting_and_arrays(self):
        out = sanitize.sanitize_payload(self.raw(), self.HEADERS)
        data, raw = out["payload"]["data"], self.raw()["data"]
        self.assertEqual(len(data), len(raw))
        (extra_key,) = [k for k, v in data.items() if isinstance(v, dict)]
        inner = data[extra_key]
        self.assertEqual(len(inner), 2)
        arrays = [v for v in inner.values() if isinstance(v, list)]
        self.assertEqual(len(arrays), 1)
        self.assertEqual(len(arrays[0]), 2)
        self.assertEqual(sorted(len(e) for e in arrays[0]), [1, 1])
        self.assertIn(
            "customer_id", arrays[0][1]
        )  # nama field yang dikenal tetap, nilainya dipseudonimkan
        self.assertNotIn("clx_X", json.dumps(out))

    def test_result_still_parses_without_losing_important_fields(self):
        out = sanitize.sanitize_payload(self.raw(), self.HEADERS)
        p = out["payload"]
        event = parse_event(
            out["headers"]["x-sambungan-event"],
            out["headers"].get("x-sambungan-delivery", ""),
            None,
            p,
        )
        self.assertEqual(
            (
                event.event_type,
                event.channel,
                event.direction,
                event.message_type,
                event.sender_type,
            ),
            ("message.sent", "whatsapp", "outbound", "text", "business_app"),
        )
        self.assertTrue(event.message_id and event.customer_id and event.ts)
        self.assertEqual(out["pseudonymized_key_count"] >= 7, True)

    def test_documented_payloads_pass_through_with_all_known_keys(self):
        hist = {
            "id": "h1",
            "channel": "whatsapp",
            "conversation_id": "c1",
            "customer_id": "c1",
            "contact": {
                "name": "Budi",
                "phone_number": "6281200001111",
                "instagram_username": None,
            },
            "direction": "OUTBOUND",
            "sender_type": "business_app",
            "agent": None,
            "message_type": "TEXT",
            "content": "x",
            "media_url": None,
            "status": "READ",
            "deleted_by_source": False,
            "timestamp": "2026-09-01T03:12:51.000Z",
        }
        out = sanitize.sanitize_payload(hist)
        self.assertEqual(out["pseudonymized_key_count"], 0)
        self.assertEqual(set(out["payload"]), set(hist))
        self.assertEqual(set(out["payload"]["contact"]), set(hist["contact"]))
        self.assertNotIn("Budi", json.dumps(out))

    def test_assert_clean_covers_key_names_and_every_header(self):
        raw, headers = self.raw(), self.HEADERS
        self.assertIn(
            "key:budi_santoso", sanitize.assert_clean(raw, '{"budi_santoso": 1}')
        )
        self.assertIn(
            "key:6281233334444", sanitize.assert_clean(raw, '{"6281233334444": 1}')
        )
        self.assertIn(
            "key:budi@example.com",
            sanitize.assert_clean(raw, '{"budi@example.com": 1}'),
        )
        self.assertIn(
            "key:alamat_rumah", sanitize.assert_clean(raw, '{"alamat_rumah": 1}')
        )  # bersarang
        self.assertIn(
            "header:x-budi-santoso",
            sanitize.assert_clean(raw, '{"x-budi-santoso": "<>"}', headers),
        )
        self.assertIn(
            "header-value:x-user-email",
            sanitize.assert_clean(raw, '{"a": "budi@example.com"}', headers),
        )
        self.assertIn(
            "header-value:cookie",
            sanitize.assert_clean(raw, '{"a": "sid=ABCDEFG"}', headers),
        )
        # nama dan nilai yang sah tidak ditandai
        self.assertEqual(
            sanitize.assert_clean(
                {"event_type": "message.sent"},
                '{"event_type": "message.sent"}',
                {"Content-Type": "application/json"},
            ),
            [],
        )

    def test_allow_key_needs_review_and_rejects_personal_looking_names(self):
        with tempfile.TemporaryDirectory() as d:
            src, dst = Path(d) / "in.json", Path(d) / "out.json"
            src.write_text(
                json.dumps(
                    {
                        "event_type": "message.failed",
                        "event_id": "e1",
                        "timestamp": "2026-12-02T10:30:00.000Z",
                        "data": {
                            "message_id": "m1",
                            "customer_id": "c1",
                            "error_code": "131047",
                        },
                    }
                )
            )
            self.assertEqual(sanitize.main([str(src), str(dst)]), 0)
            self.assertNotIn("error_code", dst.read_text())
            self.assertEqual(
                sanitize.main([str(src), str(dst), "--allow-key", "error_code"]), 0
            )
            result = json.loads(dst.read_text())
            self.assertIn("error_code", result["payload"]["data"])
            self.assertNotEqual(
                result["payload"]["data"]["error_code"], "131047"
            )  # nilainya tetap disamarkan
            self.assertEqual(
                sanitize.main([str(src), str(dst), "--allow-key", "budi@example.com"]),
                2,
            )
            self.assertEqual(
                sanitize.main([str(src), str(dst), "--allow-key", "Budi Santoso"]), 2
            )


if __name__ == "__main__":
    unittest.main()
