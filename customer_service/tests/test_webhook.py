import json
import sqlite3
import unittest
from unittest import mock

from fastapi.testclient import TestClient

from customer_service.app import create_app
from customer_service.queue import store

from .helpers import SECRET, TempCase, headers, make_payload


class WebhookTests(TempCase):
    def setUp(self):
        super().setUp()
        ollama = mock.AsyncMock()
        ollama.available.return_value = False
        self.client = TestClient(
            create_app(
                self.settings, ollama=ollama, sender=mock.Mock(), start_worker=False
            )
        )
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)

    def post(self, payload, secret=SECRET, extra=None):
        raw = json.dumps(payload).encode()
        h = headers(payload, raw, secret)
        h.update(extra or {})
        return self.client.post("/webhooks/sambungan", content=raw, headers=h)

    def jobs(self):
        with self.db.connect() as c:
            return c.execute("SELECT status FROM jobs").fetchall()

    def test_valid_signature_is_committed_before_ack(self):
        r = self.post(make_payload("message_received.json", "evt-1", "m1"))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["outcome"], "queued")
        self.assertEqual([j["status"] for j in self.jobs()], ["queued"])

    def test_invalid_signature_rejected_and_not_processed(self):
        r = self.post(
            make_payload("message_received.json", "evt-1", "m1"), secret="salah"
        )
        self.assertEqual(r.status_code, 401)
        self.assertEqual(self.jobs(), [])
        self.assertEqual(
            self.client.get("/health/ready").json()["signature_failures"], 1
        )

    def test_duplicate_delivery_makes_no_second_job(self):
        p = make_payload("message_received.json", "evt-1", "m1")
        self.assertEqual(self.post(p).status_code, 200)
        r = self.post(p)
        self.assertEqual((r.status_code, r.json()["outcome"]), (200, "duplicate"))
        self.assertEqual(len(self.jobs()), 1)

    def test_same_message_new_delivery_makes_no_second_job(self):
        self.post(make_payload("message_received.json", "evt-1", "m1"))
        r = self.post(make_payload("message_received.json", "evt-2", "m1"))
        self.assertEqual(r.json()["outcome"], "ignored")
        self.assertEqual(len(self.jobs()), 1)

    def test_database_failure_returns_retryable_status(self):
        with mock.patch.object(
            store, "ingest_event", side_effect=sqlite3.OperationalError("disk full")
        ):
            r = self.post(make_payload("message_received.json", "evt-1", "m1"))
        self.assertEqual(r.status_code, 503)
        self.assertIn("retry-after", r.headers)

    def test_oversized_body_rejected(self):
        raw = b"x" * 5000
        r = self.client.post(
            "/webhooks/sambungan", content=raw, headers={"x-sambungan-signature": "a"}
        )
        self.assertEqual(r.status_code, 413)

    def test_irrelevant_channel_and_direction_ignored(self):
        r = self.post(
            make_payload("message_received.json", "evt-1", "m1", channel="instagram")
        )
        self.assertEqual(r.json()["outcome"], "ignored")
        r = self.post(
            make_payload("message_received.json", "evt-2", "m2", direction="outbound")
        )
        self.assertEqual(r.json()["outcome"], "ignored")
        self.assertEqual(self.jobs(), [])

    def test_header_mismatch_and_malformed_acknowledged_without_job(self):
        p = make_payload("message_received.json", "evt-1", "m1")
        raw = json.dumps(p).encode()
        h = headers(p, raw)
        h["x-sambungan-event"] = "message.sent"
        self.assertEqual(
            self.client.post("/webhooks/sambungan", content=raw, headers=h).status_code,
            202,
        )
        bad = b'{"event_type": 1}'
        h2 = headers(p, bad)
        self.assertEqual(
            self.client.post(
                "/webhooks/sambungan", content=bad, headers=h2
            ).status_code,
            202,
        )
        self.assertEqual(self.jobs(), [])

    def test_tunnel_traffic_cannot_reach_admin_or_health(self):
        auth = {"authorization": "Bearer admin-token-0123456789"}
        self.assertEqual(
            self.client.get("/admin/conversations", headers=auth).status_code, 200
        )
        for path in ("/admin/conversations", "/health/ready", "/health/live"):
            r = self.client.get(path, headers={**auth, "cf-ray": "abc"})
            self.assertEqual(r.status_code, 404, path)
        r = self.post(
            make_payload("message_received.json", "evt-9", "m9"),
            extra={"cf-ray": "abc"},
        )
        self.assertEqual(r.status_code, 200)

    def test_admin_requires_token(self):
        self.assertEqual(self.client.get("/admin/conversations").status_code, 401)
        self.assertEqual(
            self.client.get(
                "/admin/conversations", headers={"authorization": "Bearer salah"}
            ).status_code,
            401,
        )

    def test_admin_pause_resume_audited_and_delete(self):
        self.post(make_payload("message_received.json", "evt-1", "m1"))
        auth = {"authorization": "Bearer admin-token-0123456789"}
        self.assertEqual(
            self.client.post(
                "/admin/conversations/cust_synthetic_1/pause", headers=auth
            ).json()["mode"],
            "paused",
        )
        self.assertEqual(
            self.client.post(
                "/admin/conversations/cust_synthetic_1/resume", headers=auth
            ).json()["mode"],
            "ai",
        )
        listing = self.client.get("/admin/conversations", headers=auth).json()
        self.assertEqual(listing[0]["phone_masked"], "6280****01")
        with self.db.connect() as c:
            self.assertEqual(
                c.execute("SELECT COUNT(*) n FROM audit_log").fetchone()["n"], 2
            )
        self.assertEqual(
            self.client.get(
                "/admin/customers/cust_synthetic_1/export", headers=auth
            ).json()["messages"][0]["message_id"],
            "m1",
        )
        self.assertEqual(
            self.client.delete(
                "/admin/customers/cust_synthetic_1", headers=auth
            ).json()["deleted_messages"],
            1,
        )
        with self.db.connect() as c:
            for table in ("messages", "jobs", "conversations", "webhook_events"):
                self.assertEqual(
                    c.execute(f"SELECT COUNT(*) n FROM {table}").fetchone()["n"],
                    0,
                    table,
                )


if __name__ == "__main__":
    unittest.main()
