"""Keamanan dan operasional: konfigurasi, pemisahan DB, sanitasi, log, retensi, backup, rate limit."""

import json
import logging
import re
import sqlite3
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from customer_service import maintenance, sanitize
from customer_service.app import create_app
from customer_service.config import Settings
from customer_service.knowledge.loader import load_all
from customer_service.queue import store
from customer_service.sambungan.schemas import parse_event
from customer_service.storage.database import Database

from .helpers import FIXTURES, SECRET, TempCase, headers, make_payload, to_event

ROOT = Path(__file__).parents[2]
PKG = ROOT / "customer_service"


class ConfigGuards(unittest.TestCase):
    def s(self, **kw):
        return replace(Settings(data_dir=Path(tempfile.mkdtemp())), **kw)

    def test_defaults_are_safe(self):
        s = Settings()
        self.assertEqual(
            (s.outbound_mode, s.host, s.retention_days), ("off", "127.0.0.1", None)
        )
        s.validate()

    def test_rejects_unsafe_values(self):
        bad = [
            dict(retention_days=0),
            dict(retention_days=-5),
            dict(admin_token="pendek"),
            dict(host="0.0.0.0"),
            dict(outbound_mode="bebas"),
            dict(
                outbound_mode="allowlist", api_key="k", webhook_secret="s"
            ),  # allowlist kosong
            dict(outbound_mode="allowlist", allowlist=frozenset({"1"})),  # tanpa secret
            dict(
                outbound_mode="live", api_key="k", webhook_secret="s"
            ),  # tanpa persetujuan
        ]
        for kw in bad:
            with self.assertRaises(ValueError, msg=kw):
                self.s(**kw).validate()
        self.s(
            outbound_mode="live",
            api_key="k",
            webhook_secret="s",
            live_approval="ref-persetujuan",
        ).validate()

    def test_data_dir_cannot_be_agent_hub_state(self):
        with self.assertRaises(ValueError):
            Settings(data_dir=Path("state")).validate()

    def test_from_env_validates(self):
        with mock.patch.dict(
            "os.environ", {"CS_DATA_DIR": tempfile.mkdtemp(), "CS_RETENTION_DAYS": "0"}
        ):
            with self.assertRaises(ValueError):
                Settings.from_env()

    def test_secrets_not_in_repr(self):
        r = repr(
            Settings(
                api_key="RAHASIA1",
                webhook_secret="RAHASIA2",
                admin_token="RAHASIA3" * 3,
                live_approval="RAHASIA4",
            )
        )
        self.assertNotIn("RAHASIA", r)


class SeparationAndSecrets(unittest.TestCase):
    def test_customer_service_never_imports_agent_hub(self):
        for py in PKG.rglob("*.py"):
            text = py.read_text()
            self.assertIsNone(
                re.search(r"^\s*(from|import)\s+hub(\.|\s|$)", text, re.M), py.name
            )
            if py.name != "config.py" and "tests" not in py.parts:
                self.assertNotIn("hub.sqlite3", text, py.name)

    def test_database_is_separate_file_from_hub(self):
        s = Settings()
        self.assertEqual(s.db_path.name, "support.sqlite3")
        self.assertNotEqual(s.db_path.parent.name, "state")

    def test_gitignore_covers_runtime_data(self):
        ignore = (ROOT / ".gitignore").read_text().split()
        for entry in ("data/", ".env", "*.sqlite3", "backups/"):
            self.assertIn(entry, ignore)

    def test_no_secret_like_values_committed(self):
        pattern = re.compile(
            r"(sb_live_[A-Za-z0-9]{8,}|AKIA[0-9A-Z]{12,}|-----BEGIN [A-Z ]*PRIVATE KEY)"
        )
        for path in list(PKG.rglob("*")) + [
            ROOT / "ecosystem.customer-service.config.js"
        ]:
            if path.is_file() and path.suffix in {
                ".py",
                ".json",
                ".md",
                ".yml",
                ".js",
                ".example",
                "",
            }:
                self.assertIsNone(
                    pattern.search(path.read_text(errors="ignore")), str(path)
                )
        self.assertNotIn("=" + "x" * 5, (PKG / ".env.example").read_text())
        for line in (PKG / ".env.example").read_text().splitlines():
            if "=" in line and not line.startswith("#"):
                key, _, value = line.partition("=")
                self.assertRegex(
                    value, r"^(off|\d{1,3})?$", key
                )  # kosong, off, atau angka bawaan


class Sanitizer(unittest.TestCase):
    RAW = {
        "event_type": "message.received",
        "event_id": "9b2f6d1e-3c7a-4f0e-9a41-0f6c1b2d3e4f",
        "timestamp": "2026-12-02T10:30:00.123Z",
        "data": {
            "message_id": "wamid.REAL123456",
            "customer_id": "clx_REALCUSTOMER",
            "customer_phone": "6281234567890",
            "whatsapp_user_id": "BSUID.987654",
            "channel": "whatsapp",
            "direction": "inbound",
            "message_type": "text",
            "content": "Nomor rekening saya 1234567890 atas nama Budi",
            "media_url": "https://cdn.example/real.jpg",
            "sender_type": "business_app",
            "profile": {"name": "Budi Santoso"},
        },
    }

    def test_no_customer_value_survives_and_structure_is_kept(self):
        out = sanitize.sanitize_payload(
            self.RAW,
            {
                "X-Sambungan-Signature": "abc",
                "X-Sambungan-Event": "message.received",
                "Cookie": "s=1",
            },
        )
        text = json.dumps(out)
        self.assertEqual(sanitize.assert_clean(self.RAW, text), [])
        for secret in (
            "6281234567890",
            "Budi",
            "REAL123456",
            "REALCUSTOMER",
            "1234567890",
            "real.jpg",
        ):
            self.assertNotIn(secret, text)
        self.assertNotIn("x-sambungan-signature", out["headers"])
        self.assertNotIn("cookie", out["headers"])
        p = out["payload"]
        self.assertEqual(
            (p["event_type"], p["data"]["direction"], p["data"]["sender_type"]),
            ("message.received", "inbound", "business_app"),
        )
        known = set(self.RAW["data"]) & sanitize.KNOWN_KEYS
        self.assertTrue(known <= set(p["data"]))  # field yang dikenal tetap ada
        self.assertEqual(
            len(p["data"]), len(self.RAW["data"])
        )  # struktur sama: field asing dipseudonimkan
        self.assertNotIn("x-sambungan-delivery", out["headers"])  # tidak dikarang
        self.assertEqual(out["delivery_header"], "absent")

    def test_sanitized_payload_still_parses(self):
        out = sanitize.sanitize_payload(self.RAW)
        event = parse_event(
            "message.received", out["payload"]["event_id"], None, out["payload"]
        )
        self.assertEqual(
            (event.channel, event.direction, event.sender_type),
            ("whatsapp", "inbound", "business_app"),
        )

    def test_cli_refuses_when_leak_detected_and_writes_otherwise(self):
        with tempfile.TemporaryDirectory() as d:
            src, dst = Path(d) / "in.json", Path(d) / "out.json"
            src.write_text(json.dumps(self.RAW))
            self.assertEqual(sanitize.main([str(src), str(dst)]), 0)
            self.assertEqual(sanitize.assert_clean(self.RAW, dst.read_text()), [])


class RealPayloadContract(unittest.TestCase):
    """Bukti integrasi nyata. Tampil SKIPPED sampai Founder menyimpan payload nyata tersanitasi."""

    REAL = FIXTURES.parent / "real"
    CATEGORIES = {
        "message_received": ("message.received", "inbound"),
        "message_sent_business_app": ("message.sent", "outbound"),
        "message_sent_api": ("message.sent", "outbound"),
        "message_failed": ("message.failed", None),
    }

    def test_each_category(self):
        for name, (event_type, direction) in self.CATEGORIES.items():
            with self.subTest(name):
                path = self.REAL / f"{name}.json"
                if not path.exists():
                    self.skipTest(
                        f"BELUM ADA payload nyata: {name}.json (lihat docs/CUSTOMER_SERVICE_CAPTURE.md)"
                    )
                data = json.loads(path.read_text())
                self.assertEqual(data.get("provenance"), "sanitized-real-capture")
                payload, hdr = data["payload"], data["headers"]
                event = parse_event(
                    hdr.get("x-sambungan-event", ""),
                    hdr.get("x-sambungan-delivery", ""),
                    None,
                    payload,
                )
                self.assertEqual(event.event_type, event_type)
                if direction:
                    self.assertEqual(event.direction, direction)

    def test_synthetic_fixtures_are_labelled_not_real(self):
        self.assertTrue((FIXTURES / "message_received.json").exists())
        for f in FIXTURES.glob("*.json"):
            self.assertNotIn(
                "provenance", json.loads(f.read_text())
            )  # sintetis tidak pernah mengaku nyata


class WebhookHardening(TempCase):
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

    def post(self, payload, secret=SECRET):
        raw = json.dumps(payload).encode()
        return self.client.post(
            "/webhooks/sambungan", content=raw, headers=headers(payload, raw, secret)
        )

    def test_signature_flood_cannot_block_valid_events(self):
        for i in range(200):
            self.post(
                make_payload("message_received.json", f"bad{i}", f"b{i}"),
                secret="salah",
            )
        r = self.post(make_payload("message_received.json", "good1", "g1"))
        self.assertEqual(r.status_code, 200)

    def test_flood_of_bad_signatures_gets_throttled(self):
        codes = {
            self.post(
                make_payload("message_received.json", f"bad{i}", f"b{i}"),
                secret="salah",
            ).status_code
            for i in range(80)
        }
        self.assertEqual(codes, {401, 429})

    def test_logs_contain_no_message_text_phone_or_secrets(self):
        payload = make_payload(
            "message_received.json",
            "log1",
            "log_m1",
            content="RAHASIA-ISI-PESAN",
            customer_phone="628123456789",
        )
        with self.assertLogs(level="DEBUG") as logs:
            logging.getLogger("cs.test").info("pemancing")
            self.post(payload)
            self.post(
                make_payload("message_received.json", "log2", "log_m2"), secret="salah"
            )
        joined = "\n".join(logs.output)
        for forbidden in (
            "RAHASIA-ISI-PESAN",
            "628123456789",
            SECRET,
            self.settings.admin_token,
            self.settings.api_key,
        ):
            self.assertNotIn(forbidden, joined)

    def test_capture_stores_only_sanitized_shape(self):
        cap = self.settings.data_dir / "captures"
        s = replace(self.settings, capture_dir=cap)
        ollama = mock.AsyncMock()
        ollama.available.return_value = False
        with TestClient(
            create_app(s, ollama=ollama, sender=mock.Mock(), start_worker=False)
        ) as client:
            p = make_payload(
                "message_received.json",
                "cap1",
                "cap_m1",
                content="ISI-RAHASIA-PELANGGAN",
                customer_phone="628123456789",
            )
            raw = json.dumps(p).encode()
            self.assertEqual(
                client.post(
                    "/webhooks/sambungan", content=raw, headers=headers(p, raw)
                ).status_code,
                200,
            )
        files = list(cap.glob("*.json"))
        self.assertEqual(len(files), 1)
        text = files[0].read_text()
        for forbidden in ("ISI-RAHASIA-PELANGGAN", "628123456789", "cap_m1", SECRET):
            self.assertNotIn(forbidden, text)
        self.assertEqual(json.loads(text)["provenance"], "sanitized-real-capture")


class UnknownShapeDiagnostics(TempCase):
    """Payload bertanda tangan sah tetapi bentuknya tidak dikenal parser: harus terlihat penyebabnya, tanpa bocor."""

    def setUp(self):
        super().setUp()
        self.cap = self.settings.data_dir / "captures"
        s = replace(self.settings, capture_dir=self.cap)
        ollama = mock.AsyncMock()
        ollama.available.return_value = False
        self.client = TestClient(
            create_app(s, ollama=ollama, sender=mock.Mock(), start_worker=False)
        )
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)

    def post(self, payload, **override):
        raw = json.dumps(payload).encode()
        h = headers(payload, raw)
        h.update(override)
        return self.client.post("/webhooks/sambungan", content=raw, headers=h)

    def counter(self, name):
        with self.db.connect() as c:
            row = c.execute(
                "SELECT value FROM checkpoints WHERE name=?", (name,)
            ).fetchone()
        return int(row["value"]) if row else 0

    def test_unknown_shape_is_acknowledged_logged_counted_and_captured_sanitized(self):
        p = make_payload(
            "message_received.json",
            "u1",
            "m1",
            content="ISI-RAHASIA-PELANGGAN",
            customer_phone="628123456789",
        )
        p["timestamp"] = 1796219782  # epoch angka, bukan teks ISO
        with self.assertLogs("cs.webhook", level="WARNING") as logs:
            r = self.post(p)
        self.assertEqual(r.status_code, 202)
        self.assertEqual(self.counter("invalid_events"), 1)
        self.assertTrue(any("timestamp" in line for line in logs.output))
        files = list(self.cap.glob("*invalid-*.json"))
        self.assertEqual(len(files), 1)
        text = files[0].read_text()
        self.assertEqual(json.loads(text)["parse_error"], "timestamp")
        for forbidden in ("ISI-RAHASIA-PELANGGAN", "628123456789", SECRET):
            self.assertNotIn(forbidden, text)
            self.assertNotIn(forbidden, "\n".join(logs.output))

    def test_other_rejection_reasons_are_named(self):
        def post_mutated(mutate, tag):
            p = make_payload("message_received.json", f"u-{tag}", f"m-{tag}")
            hdr_source = json.loads(json.dumps(p))
            mutate(p)
            raw = json.dumps(p).encode()
            return self.client.post(
                "/webhooks/sambungan", content=raw, headers=headers(hdr_source, raw)
            )

        cases = {
            "message_id": lambda p: p["data"].update(message_id=12345),
            "customer_id": lambda p: p["data"].pop("customer_id"),
            "struktur": lambda p: p.pop("data"),
        }
        for reason, mutate in cases.items():
            self.assertEqual(post_mutated(mutate, reason).status_code, 202, reason)
        reasons = sorted(
            json.loads(f.read_text())["parse_error"]
            for f in self.cap.glob("*invalid-*.json")
        )
        self.assertEqual(reasons, ["customer_id", "message_id", "struktur"])

    def test_header_mismatch_reason_and_non_json_body(self):
        p = make_payload("message_received.json", "u2", "m2")
        self.assertEqual(
            self.post(p, **{"x-sambungan-event": "message.sent"}).status_code, 202
        )
        self.assertEqual(
            json.loads(next(self.cap.glob("*invalid-*.json")).read_text())[
                "parse_error"
            ],
            "header event tidak cocok",
        )
        raw = b"bukan json sama sekali"
        h = headers(p, raw)
        self.assertEqual(
            self.client.post("/webhooks/sambungan", content=raw, headers=h).status_code,
            202,
        )
        self.assertEqual(self.counter("invalid_events"), 2)
        self.assertEqual(
            len(list(self.cap.glob("*.json"))), 1
        )  # tubuh bukan JSON: tidak ada yang bisa disanitasi

    def test_nothing_is_stored_as_a_message_or_job_for_unknown_shape(self):
        p = make_payload("message_received.json", "u3", "m3")
        p["timestamp"] = 1
        self.post(p)
        with self.db.connect() as c:
            for table in ("messages", "jobs", "conversations", "webhook_events"):
                self.assertEqual(
                    c.execute(f"SELECT COUNT(*) n FROM {table}").fetchone()["n"],
                    0,
                    table,
                )

    def test_valid_event_still_returns_200_and_is_captured_without_error_marker(self):
        r = self.post(make_payload("message_received.json", "ok1", "okm1"))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(list(self.cap.glob("*invalid-*.json")), [])
        self.assertEqual(len(list(self.cap.glob("*message_received.json"))), 1)


class DeliveryHeaderHandling(TempCase):
    """Header X-Sambungan-Delivery tidak lagi menolak event: dicatat, dan event_id payload menjadi kunci dedup."""

    def setUp(self):
        super().setUp()
        self.cap = self.settings.data_dir / "captures"
        s = replace(self.settings, capture_dir=self.cap)
        ollama = mock.AsyncMock()
        ollama.available.return_value = False
        self.client = TestClient(
            create_app(s, ollama=ollama, sender=mock.Mock(), start_worker=False)
        )
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)

    def post(self, payload, delivery="__ok__"):
        raw = json.dumps(payload).encode()
        h = headers(payload, raw)
        if delivery is None:
            h.pop("x-sambungan-delivery")
        elif delivery != "__ok__":
            h["x-sambungan-delivery"] = delivery
        return self.client.post("/webhooks/sambungan", content=raw, headers=h)

    def counter(self, name):
        with self.db.connect() as c:
            row = c.execute(
                "SELECT value FROM checkpoints WHERE name=?", (name,)
            ).fetchone()
        return int(row["value"]) if row else 0

    def test_parser_records_header_status(self):
        p = make_payload("message_received.json", "d1", "m1")
        for sent, expected in (("d1", "match"), ("lain", "differs"), ("", "absent")):
            self.assertEqual(
                parse_event(p["event_type"], sent, None, p).delivery_header, expected
            )

    def test_empty_event_id_is_still_rejected(self):
        p = make_payload("message_received.json", "", "m1")
        with self.assertRaises(Exception) as cm:
            parse_event(p["event_type"], "", None, p)
        self.assertEqual(str(cm.exception), "event_id")

    def test_event_header_mismatch_is_still_rejected(self):
        p = make_payload("message_received.json", "d2", "m2")
        with self.assertRaises(Exception) as cm:
            parse_event("message.sent", "d2", None, p)
        self.assertEqual(str(cm.exception), "header event tidak cocok")

    def test_event_with_different_or_missing_delivery_header_is_processed_and_logged(
        self,
    ):
        for i, delivery in enumerate(("nilai-lain-dari-event-id", None)):
            p = make_payload("message_received.json", f"dh{i}", f"dm{i}")
            with self.assertLogs("cs.webhook", level="WARNING") as logs:
                r = self.post(p, delivery)
            self.assertEqual((r.status_code, r.json()["outcome"]), (200, "queued"))
            self.assertTrue(any("X-Sambungan-Delivery" in line for line in logs.output))
        self.assertEqual(self.counter("delivery_header_anomalies"), 2)
        self.assertEqual(self.counter("invalid_events"), 0)
        with self.db.connect() as c:
            self.assertEqual(
                c.execute("SELECT COUNT(*) n FROM jobs").fetchone()["n"], 2
            )

    def test_matching_header_logs_no_anomaly(self):
        r = self.post(make_payload("message_received.json", "dh9", "dm9"))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.counter("delivery_header_anomalies"), 0)

    def test_retry_with_changing_delivery_header_is_still_deduplicated_by_event_id(
        self,
    ):
        p = make_payload("message_received.json", "same-event", "same-msg")
        self.assertEqual(self.post(p, "attempt-1").json()["outcome"], "queued")
        self.assertEqual(self.post(p, "attempt-2").json()["outcome"], "duplicate")
        with self.db.connect() as c:
            self.assertEqual(
                c.execute("SELECT COUNT(*) n FROM jobs").fetchone()["n"], 1
            )

    def test_sanitizer_reports_header_state_without_fabricating(self):
        raw = {
            "event_type": "message.received",
            "event_id": "EVT-REAL-1",
            "timestamp": "2026-12-02T10:30:00.000Z",
            "data": {
                "message_id": "m",
                "customer_id": "c",
                "channel": "whatsapp",
                "direction": "inbound",
                "message_type": "text",
            },
        }
        absent = sanitize.sanitize_payload(
            raw, {"X-Sambungan-Event": "message.received"}
        )
        self.assertEqual(absent["delivery_header"], "absent")
        self.assertNotIn("x-sambungan-delivery", absent["headers"])
        differs = sanitize.sanitize_payload(
            raw,
            {
                "X-Sambungan-Delivery": "BUKAN-EVENT-ID",
                "X-Sambungan-Event": "message.received",
            },
        )
        self.assertEqual(differs["delivery_header"], "differs")
        self.assertEqual(differs["headers"]["x-sambungan-delivery"], "<disamarkan>")
        match = sanitize.sanitize_payload(raw, {"X-Sambungan-Delivery": "EVT-REAL-1"})
        self.assertEqual(match["delivery_header"], "match")
        self.assertEqual(
            match["headers"]["x-sambungan-delivery"], match["payload"]["event_id"]
        )
        for out in (absent, differs, match):
            self.assertNotIn("EVT-REAL-1", json.dumps(out))
            self.assertNotIn("BUKAN-EVENT-ID", json.dumps(out))

    PAYLOAD = {"event_type": "message.received", "event_id": "e", "data": {}}

    def test_unregistered_x_sambungan_header_names_are_pseudonymized_even_with_personal_data(
        self,
    ):
        hdrs = {
            "X-Sambungan-Attempt": "3",
            "X-Sambungan-Customer-6281233334444": "6281233334444",
            "X-Sambungan-Budi-Santoso": "Budi",
            "X-Sambungan-Signature": "SIGRAHASIA",
            "X-Orang-Budi": "Budi",
        }
        out = sanitize.sanitize_payload(self.PAYLOAD, hdrs)
        text = json.dumps(out)
        for leaked in (
            "6281233334444",
            "budi-santoso",
            "customer-628",
            "attempt",
            "x-orang-budi",
            "sigrahasia",
        ):
            self.assertNotIn(leaked, text.lower())
        self.assertNotIn("x-sambungan-signature", out["headers"])
        self.assertTrue(sum(k.startswith("x-redacted-") for k in out["headers"]) >= 4)
        self.assertEqual(sanitize.assert_clean(self.PAYLOAD, text, hdrs), [])

    def test_assert_clean_catches_a_leaked_provider_style_header_name(self):
        hdrs = {"X-Sambungan-Customer-6281233334444": "x"}
        leaks = sanitize.assert_clean(
            self.PAYLOAD, '{"x-sambungan-customer-6281233334444": "<disamarkan>"}', hdrs
        )
        self.assertEqual(leaks, ["header:x-sambungan-customer-6281233334444"])

    def test_registered_header_name_is_kept_but_its_value_stays_hidden(self):
        hdrs = {"X-Sambungan-Attempt": "3"}
        out = sanitize.sanitize_payload(
            self.PAYLOAD, hdrs, extra_headers=("x-sambungan-attempt",)
        )
        self.assertEqual(out["headers"]["x-sambungan-attempt"], "<disamarkan>")
        self.assertEqual(
            sanitize.assert_clean(
                self.PAYLOAD,
                json.dumps(out),
                hdrs,
                extra_headers=("x-sambungan-attempt",),
            ),
            [],
        )

    def test_allow_header_accepts_only_letter_only_provider_names(self):
        import io
        from contextlib import redirect_stderr

        with tempfile.TemporaryDirectory() as d:
            src, dst = Path(d) / "in.json", Path(d) / "out.json"
            src.write_text(json.dumps(self.PAYLOAD))
            for bad in (
                "x-sambungan-customer-6281233334444",
                "x-sambungan-budi@example.com",
                "x-orang-budi",
                "X-Sambungan-Attempt",
                "x-sambungan-",
            ):
                with redirect_stderr(io.StringIO()):
                    self.assertEqual(
                        sanitize.main([str(src), str(dst), "--allow-header", bad]),
                        2,
                        bad,
                    )
            self.assertEqual(
                sanitize.main(
                    [str(src), str(dst), "--allow-header", "x-sambungan-attempt"]
                ),
                0,
            )

    def test_capture_allow_headers_setting_is_validated(self):
        base = Settings(data_dir=Path(tempfile.mkdtemp()))
        replace(
            base, capture_allow_headers=frozenset({"x-sambungan-attempt"})
        ).validate()
        for bad in (
            "x-sambungan-customer-6281233334444",
            "x-sambungan-a@b",
            "x-lain-header",
        ):
            with self.assertRaises(ValueError, msg=bad):
                replace(base, capture_allow_headers=frozenset({bad})).validate()

    def test_webhook_capture_hides_personal_header_names_and_logs_only_safe_ones(self):
        p = make_payload("message_received.json", "hc1", "hm1")
        raw = json.dumps(p).encode()
        h = headers(p, raw)
        h["X-Sambungan-Attempt"] = "2"
        h["X-Sambungan-Customer-6281233334444"] = "6281233334444"
        with self.assertLogs("cs.webhook", level="INFO") as logs:
            self.assertEqual(
                self.client.post(
                    "/webhooks/sambungan", content=raw, headers=h
                ).status_code,
                200,
            )
        joined = "\n".join(logs.output)
        self.assertIn(
            "x-sambungan-attempt", joined
        )  # nama aman tampil di log lokal agar bisa didaftarkan
        self.assertIn("+1 nama lain disamarkan", joined)
        self.assertNotIn("6281233334444", joined)
        text = next(self.cap.glob("*message_received.json")).read_text()
        self.assertNotIn("6281233334444", text)
        self.assertNotIn("x-sambungan-attempt", text)

    def test_webhook_capture_keeps_registered_header_name(self):
        cap = self.settings.data_dir / "captures2"
        s = replace(
            self.settings,
            capture_dir=cap,
            capture_allow_headers=frozenset({"x-sambungan-attempt"}),
        )
        ollama = mock.AsyncMock()
        ollama.available.return_value = False
        with TestClient(
            create_app(s, ollama=ollama, sender=mock.Mock(), start_worker=False)
        ) as client:
            p = make_payload("message_received.json", "hc2", "hm2")
            raw = json.dumps(p).encode()
            h = headers(p, raw)
            h["X-Sambungan-Attempt"] = "2"
            self.assertEqual(
                client.post("/webhooks/sambungan", content=raw, headers=h).status_code,
                200,
            )
        saved = json.loads(next(cap.glob("*message_received.json")).read_text())
        self.assertEqual(saved["headers"]["x-sambungan-attempt"], "<disamarkan>")


class RetentionAndBackup(TempCase):
    def seed(self, n=3):
        for i in range(n):
            store.ingest_event(
                self.db,
                to_event(make_payload("message_received.json", f"e{i}", f"m{i}")),
            )

    def test_retention_value_validated(self):
        for bad in (0, -1, 1.5, "30"):
            with self.assertRaises(ValueError):
                maintenance.purge_expired(self.db, bad)

    def test_purge_keeps_recent_and_unresolved_sends(self):
        self.seed()
        with self.db.transaction() as c:
            c.execute("UPDATE messages SET ts=ts-100*86400 WHERE message_id='m0'")
            c.execute("UPDATE messages SET ts=ts-100*86400 WHERE message_id='m1'")
            c.execute(
                "INSERT INTO outbound(customer_id, content_hash, status, created_at, updated_at) VALUES ('cust_synthetic_1','h','ambiguous',1,1)"
            )
        self.assertEqual(
            maintenance.purge_expired(self.db, 30)["messages"], 0
        )  # pengiriman ambigu melindungi percakapan
        with self.db.transaction() as c:
            c.execute("DELETE FROM outbound")
        self.assertEqual(maintenance.purge_expired(self.db, 30)["messages"], 2)
        with self.db.connect() as c:
            self.assertEqual(
                [r["message_id"] for r in c.execute("SELECT message_id FROM messages")],
                ["m2"],
            )

    def test_delete_customer_removes_identifier_from_audit(self):
        self.seed(1)
        from customer_service.conversations import manager

        with self.db.transaction() as c:
            manager.set_mode(
                self.db, c, "cust_synthetic_1", "paused", "admin_pause", "admin:cli"
            )
        maintenance.delete_customer(self.db, "cust_synthetic_1", "admin:cli")
        with self.db.connect() as c:
            self.assertEqual(
                c.execute(
                    "SELECT COUNT(*) n FROM audit_log WHERE customer_id IS NOT NULL"
                ).fetchone()["n"],
                0,
            )
            self.assertEqual(
                c.execute("SELECT COUNT(*) n FROM audit_log").fetchone()["n"], 2
            )  # jejak aksi tetap ada

    def test_backup_verified_rotated_private_and_restorable(self):
        import os
        import time

        self.seed()
        paths = []
        for _ in range(4):
            paths.append(maintenance.backup(self.db, self.settings.backup_dir, keep=2))
            time.sleep(0.002)
        self.assertEqual(
            len(list(self.settings.backup_dir.glob("support-*.sqlite3"))), 2
        )
        newest = paths[-1]
        if os.name == "posix":
            self.assertEqual(newest.stat().st_mode & 0o077, 0)
        # pulihkan ke lokasi baru lalu pastikan layanan bisa memakainya (FTS dan data utuh)
        with tempfile.TemporaryDirectory() as d:
            target = Path(d) / "support.sqlite3"
            maintenance.restore(newest, target, Path(d) / "safety")
            restored = Database(target)
            restored.initialize()
            with restored.connect() as c:
                self.assertEqual(
                    c.execute("SELECT COUNT(*) n FROM messages").fetchone()["n"], 3
                )
                c.execute("SELECT * FROM chunks_fts LIMIT 1").fetchall()

    def test_restore_rejects_corrupt_or_foreign_backup(self):
        with tempfile.TemporaryDirectory() as d:
            bad = Path(d) / "bad.sqlite3"
            bad.write_bytes(b"bukan sqlite")
            with self.assertRaises((RuntimeError, sqlite3.DatabaseError)):
                maintenance.restore(bad, Path(d) / "t.sqlite3", Path(d) / "s")
            other = Path(d) / "other.sqlite3"
            c = sqlite3.connect(other)
            c.execute("CREATE TABLE x(a)")
            c.commit()
            c.close()
            with self.assertRaises(RuntimeError):
                maintenance.restore(other, Path(d) / "t2.sqlite3", Path(d) / "s")


if __name__ == "__main__":
    unittest.main()


class StagingPreflight(TempCase):
    def test_default_settings_fail_for_missing_secrets_but_outbound_is_off(self):
        from customer_service.cli import preflight

        results = dict((m, lvl) for lvl, m in preflight(self.settings, self.db))
        self.assertEqual(results["outbound OFF"], "OK")

    def test_any_outbound_mode_fails_preflight(self):
        from customer_service.cli import preflight

        s = replace(self.settings, outbound_mode="allowlist")
        fails = [m for lvl, m in preflight(s, self.db) if lvl == "FAIL"]
        self.assertIn("CS_OUTBOUND_MODE harus off untuk staging baca-saja", fails)

    def test_missing_secrets_fail_and_complete_config_passes(self):
        from customer_service.cli import preflight

        bad = replace(self.settings, webhook_secret="", admin_token="")
        self.assertGreaterEqual(
            len([1 for lvl, _ in preflight(bad, self.db) if lvl == "FAIL"]), 2
        )
        good = replace(
            self.settings, api_key="", capture_dir=self.settings.data_dir / "captures"
        )
        self.assertEqual(
            [m for lvl, m in preflight(good, self.db) if lvl == "FAIL"], []
        )


class LocalSetup(unittest.TestCase):
    def test_setup_creates_safe_defaults_without_secrets_and_never_overwrites(self):
        import io
        import os
        from contextlib import redirect_stdout

        from customer_service import cli
        from customer_service.setup_local import run_setup

        with tempfile.TemporaryDirectory() as d:
            data = Path(d) / "cs"
            notes = run_setup(data, PKG)
            env = (data / ".env").read_text()
            self.assertTrue(
                all(
                    (data / n).is_dir()
                    for n in ("knowledge", "captures", "backups", "logs")
                )
            )
            self.assertEqual(
                len(list((data / "knowledge" / "_contoh").glob("*.md"))), 8
            )
            self.assertEqual(list((data / "knowledge").glob("*.md")), [])
            lines = env.splitlines()
            for expected in (
                "CS_OUTBOUND_MODE=off",
                "CS_SAMBUNGAN_API_KEY=",
                "CS_SAMBUNGAN_WEBHOOK_SECRET=",
                "CS_OLLAMA_MODEL=",
                "CS_RETENTION_DAYS=30",
            ):
                self.assertIn(expected, lines)
            token = [
                ln.split("=", 1)[1]
                for ln in env.splitlines()
                if ln.startswith("CS_ADMIN_TOKEN=")
            ][0]
            self.assertGreaterEqual(len(token), 32)
            self.assertNotIn(token, "\n".join(notes))  # token tidak pernah dicetak
            if os.name == "posix":
                self.assertEqual((data / ".env").stat().st_mode & 0o077, 0)
            # template tidak pernah aktif: ada di _contoh
            self.assertEqual(load_all(data / "knowledge")[0], [])
            # konfigurasi hasilnya valid dan outbound off
            with mock.patch.dict("os.environ", {"CS_DATA_DIR": str(data)}):
                s = Settings.from_env()
            self.assertEqual(
                (s.outbound_mode, s.api_key, s.retention_days), ("off", "", 30)
            )
            # jalankan ulang: tidak menimpa .env maupun dokumen yang sudah diubah
            (data / ".env").write_text("SENTINEL=1\n")
            (data / "knowledge" / "pricing.md").write_text("ubahan founder")
            again = run_setup(data, PKG)
            self.assertEqual((data / ".env").read_text(), "SENTINEL=1\n")
            self.assertEqual(
                (data / "knowledge" / "pricing.md").read_text(), "ubahan founder"
            )
            self.assertTrue(any("TIDAK diubah" in n for n in again))
            # lewat CLI
            with (
                mock.patch.dict("os.environ", {"CS_DATA_DIR": str(Path(d) / "cli")}),
                redirect_stdout(io.StringIO()) as out,
            ):
                self.assertEqual(cli.main(["setup"]), 0)
            self.assertIn(".env dibuat", out.getvalue())
            self.assertNotRegex(out.getvalue(), r"[A-Za-z0-9_-]{40,}")


class Pm2Config(unittest.TestCase):
    def test_ecosystem_runs_service_and_tunnel_as_separate_processes(self):
        import shutil
        import subprocess

        node = shutil.which("node")
        if not node:
            self.skipTest("Node.js tidak tersedia")
        out = subprocess.run(
            [
                node,
                "-e",
                "console.log(JSON.stringify(require('./ecosystem.customer-service.config.js')))",
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        apps = {a["name"]: a for a in json.loads(out)["apps"]}
        self.assertEqual(
            set(apps), {"vanillate-customer-service", "vanillate-cs-tunnel"}
        )
        self.assertEqual(
            apps["vanillate-customer-service"]["args"], ["-m", "customer_service"]
        )
        self.assertEqual(apps["vanillate-cs-tunnel"]["args"][:2], ["tunnel", "run"])
        for app in apps.values():
            self.assertEqual(
                (app["instances"], app["exec_mode"], app["interpreter"]),
                (1, "fork", "none"),
            )
        # tidak boleh bergabung dengan proses Agent Hub
        self.assertNotIn("vanillate-agent-hub", apps)


class DraftsCommand(TempCase):
    def test_drafts_shows_question_and_draft_locally(self):
        import io
        from contextlib import redirect_stdout

        from customer_service import cli
        from customer_service.queue import store

        store.ingest_event(
            self.db,
            to_event(
                make_payload(
                    "message_received.json",
                    "dr1",
                    "drm1",
                    content="Bagaimana cara mengundang bot?",
                )
            ),
        )
        with self.db.transaction() as c:
            c.execute(
                "UPDATE jobs SET status='skipped', reason='outbound_disabled', attempts=2, llm_ms=34687, draft='Buka halaman undangan resmi.'"
            )
        buf = io.StringIO()
        with (
            mock.patch.dict("os.environ", {"CS_DATA_DIR": str(self.settings.data_dir)}),
            redirect_stdout(buf),
        ):
            self.assertEqual(cli.main(["drafts"]), 0)
        out = buf.getvalue()
        for expected in (
            "outbound_disabled",
            "Bagaimana cara mengundang bot?",
            "Buka halaman undangan resmi.",
            "llm_ms=34687",
            "jangan dibagikan",
        ):
            self.assertIn(expected, out)


class OllamaPatience(unittest.TestCase):
    def test_defaults_give_ai_long_time_and_lease_covers_it(self):
        from customer_service.config import Settings
        from customer_service.queue import store

        s = Settings()
        self.assertGreaterEqual(s.ollama_timeout, 600)
        self.assertGreater(store.LEASE_SECONDS, s.ollama_timeout)

    def test_keep_alive_sent_to_ollama(self):
        import asyncio
        import json

        import httpx

        from customer_service.ai.ollama_client import OllamaClient

        seen = {}

        def handler(request):
            seen.update(json.loads(request.content))
            return httpx.Response(200, json={"message": {"content": "{}"}})

        c = OllamaClient(
            "http://x", "m", transport=httpx.MockTransport(handler), keep_alive="30m"
        )
        asyncio.run(c.chat([{"role": "user", "content": "hi"}]))
        self.assertEqual(seen["keep_alive"], "30m")


class HandoverAndClarifySettings(unittest.TestCase):
    def load(self, **env):
        import os
        from unittest import mock

        base = {"CS_DATA_DIR": tempfile.mkdtemp()}
        with mock.patch.dict(os.environ, {**base, **env}, clear=False):
            for k in ("CS_HUMAN_IDLE_RESUME_HOURS", "CS_MAX_CLARIFICATIONS"):
                if k not in env:
                    os.environ.pop(k, None)
            return Settings.from_env()

    def test_defaults_are_two_hours_and_two_questions(self):
        s = self.load()
        self.assertEqual((s.human_idle_resume_hours, s.max_clarifications), (2.0, 2))

    def test_zero_turns_each_feature_off_and_is_valid(self):
        s = self.load(CS_HUMAN_IDLE_RESUME_HOURS="0", CS_MAX_CLARIFICATIONS="0")
        self.assertEqual((s.human_idle_resume_hours, s.max_clarifications), (0.0, 0))
        s.validate()

    def test_out_of_range_values_are_rejected(self):
        for bad in (
            dict(human_idle_resume_hours=-1.0),
            dict(human_idle_resume_hours=1000.0),
            dict(max_clarifications=-1),
            dict(max_clarifications=6),
        ):
            with self.assertRaises(ValueError, msg=str(bad)):
                replace(Settings(data_dir=Path(tempfile.mkdtemp())), **bad).validate()
