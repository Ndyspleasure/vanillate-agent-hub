"""Human handover: bukti asal pesan, race condition, dan indikator untuk admin."""

import time

from customer_service.ai import rules as ai_rules
from customer_service.conversations import handover, manager
from customer_service.queue import reconcile, store
from customer_service.sambungan.client import Ambiguous, RateLimited, SendResult

from .helpers import iso, make_payload, to_event
from .test_processor import FakeOllama, FakeSender, ProcessorBase

AI_TEXT = "Buka https://vanillate.id/invite lalu pilih server."


class HookedSender(FakeSender):
    """Pengirim yang menjalankan callback selama panggilan API berlangsung (simulasi race)."""

    def __init__(self, during, result):
        super().__init__()
        self.during, self.result = during, result

    def send_text(self, customer_id, content):
        self.during()
        self.sent.append((customer_id, content))
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


class HandoverBase(ProcessorBase):
    def manual(self, event_id, message_id, content=AI_TEXT, **data):
        p = make_payload(
            "message_sent_business_app.json",
            event_id,
            message_id,
            content=content,
            **data,
        )
        return store.ingest_event(self.db, to_event(p))

    def hook(self, event_id, message_id, **kw):
        def run():
            return self.manual(event_id, message_id, **kw)

        return run

    def conv(self):
        with self.db.connect() as c:
            return manager.get(c, "cust_synthetic_1")

    def table(self, name):
        with self.db.connect() as c:
            return [dict(r) for r in c.execute(f"SELECT * FROM {name}")]


class OriginProof(HandoverBase):
    def test_manual_message_with_identical_text_is_not_ai(self):
        # AI mengirim, hasil ambigu. Admin mengirim teks IDENTIK dari Business app.
        self.inbound()
        self.run_one(FakeOllama(self.reply), FakeSender(Ambiguous("timeout")))
        self.assertEqual(self.table("outbound")[0]["status"], "ambiguous")
        draft = ai_rules.with_disclaimer(
            self.job()["draft"], self.settings.ai_disclaimer
        )
        manual = {
            "id": "man1",
            "customer_id": "cust_synthetic_1",
            "direction": "OUTBOUND",
            "sender_type": "business_app",
            "content": draft,
            "contact": {},
            "timestamp": iso(),
        }

        class History:
            def history(self, **_):
                return iter([manual])

        # rekonsiliasi pengiriman tidak boleh menganggap pesan manual sebagai balasan AI
        self.assertEqual(reconcile.reconcile_ambiguous(self.db, History())["sent"], 0)
        self.assertEqual(self.table("outbound")[0]["status"], "ambiguous")
        self.assertIsNone(self.table("outbound")[0]["message_id"])
        # dan riwayat yang sama membuktikan takeover manusia
        reconcile.reconcile_history(self.db, History())  # inisialisasi checkpoint
        reconcile.reconcile_history(self.db, History())
        self.assertEqual(self.conv()["mode"], "human_active")
        self.assertEqual(self.conv()["mode_reason"], "admin:business_app")

    def test_api_origin_with_matching_text_resolves_ambiguous_send(self):
        self.inbound()
        self.run_one(FakeOllama(self.reply), FakeSender(Ambiguous("timeout")))
        draft = ai_rules.with_disclaimer(
            self.job()["draft"], self.settings.ai_disclaimer
        )

        class History:
            def history(self, **_):
                return iter(
                    [
                        {
                            "id": "api1",
                            "customer_id": "cust_synthetic_1",
                            "direction": "OUTBOUND",
                            "sender_type": "business",
                            "status": "SENT",
                            "content": draft,
                            "timestamp": iso(),
                        }
                    ]
                )

        self.assertEqual(reconcile.reconcile_ambiguous(self.db, History())["sent"], 1)
        self.assertEqual(self.table("outbound")[0]["message_id"], "api1")
        self.assertEqual(self.job()["status"], "sent")

    def test_missing_sender_type_never_resolves_by_text(self):
        self.inbound()
        self.run_one(FakeOllama(self.reply), FakeSender(Ambiguous("timeout")))
        draft = ai_rules.with_disclaimer(
            self.job()["draft"], self.settings.ai_disclaimer
        )

        class History:
            def history(self, **_):
                return iter(
                    [
                        {
                            "id": "x",
                            "direction": "OUTBOUND",
                            "content": draft,
                            "timestamp": iso(),
                        }
                    ]
                )

        self.assertEqual(reconcile.reconcile_ambiguous(self.db, History())["sent"], 0)

    def test_message_id_is_the_primary_proof(self):
        self.inbound()
        self.run_one(FakeOllama(self.reply), FakeSender(SendResult("out_ID", "sent")))
        self.assertEqual(
            self.manual("s1", "out_ID", content="teks apa saja"), "recorded"
        )
        self.assertEqual(self.conv()["mode"], "ai")
        # id berbeda dengan teks identik = manual
        self.assertEqual(self.manual("s2", "other_ID"), "takeover")
        self.assertEqual(self.conv()["mode"], "human_active")

    def test_unproven_outbound_pauses_and_flags_for_admin(self):
        self.assertEqual(self.manual("s1", "unknown1"), "takeover")
        c = self.conv()
        self.assertEqual(
            (c["mode"], c["mode_reason"]), ("human_active", "unverified_outbound")
        )
        self.assertEqual(
            (c["needs_attention"], c["attention_reason"]), (1, "unverified_outbound")
        )


class RaceConditions(HandoverBase):
    def test_webhook_arrives_before_api_response_for_own_message(self):
        self.inbound()
        echo = self.hook("echo1", "out_1", content=AI_TEXT)
        sender = HookedSender(echo, SendResult("out_1", "sent"))
        self.run_one(FakeOllama(self.reply), sender)
        self.assertEqual(self.job()["status"], "sent")
        self.assertEqual(
            self.conv()["mode"], "ai"
        )  # echo cocok id respons: bukan takeover
        self.assertEqual(self.table("pending_outbound"), [])

    def test_admin_sends_while_ai_is_sending(self):
        self.inbound()
        admin = self.hook("adm1", "admin_msg_1", content="Halo, admin di sini")
        sender = HookedSender(admin, SendResult("out_2", "sent"))
        self.run_one(FakeOllama(self.reply), sender)
        c = self.conv()
        self.assertEqual(
            (c["mode"], c["mode_reason"]), ("human_active", "admin_during_send")
        )
        self.assertEqual(c["needs_attention"], 1)
        self.assertEqual(self.table("pending_outbound"), [])

    def test_admin_with_identical_text_during_send_still_pauses(self):
        self.inbound()
        admin = self.hook("adm1", "admin_msg_1", content=AI_TEXT)
        self.run_one(
            FakeOllama(self.reply), HookedSender(admin, SendResult("out_3", "sent"))
        )
        self.assertEqual(self.conv()["mode"], "human_active")

    def test_admin_during_failed_send_pauses(self):
        self.inbound()
        admin = self.hook("adm1", "admin_msg_1", content="halo")
        self.run_one(FakeOllama(self.reply), HookedSender(admin, RateLimited(30)))
        self.assertEqual(self.conv()["mode"], "human_active")
        self.assertEqual(self.job()["status"], "queued")

    def test_admin_reply_between_claim_and_gate_blocks_send(self):
        self.inbound()
        self.manual("adm0", "admin_msg_0", content="saya bantu ya", sender_type="agent")
        sender = FakeSender()
        self.run_one(FakeOllama(self.reply), sender)
        self.assertEqual(sender.sent, [])

    def test_ambiguous_outbound_blocks_next_reply_until_reconciled(self):
        self.inbound()
        self.run_one(FakeOllama(self.reply), FakeSender(Ambiguous("x")))
        self.inbound("kalau lewat server lain, bagaimana mengundang bot?")
        sender = FakeSender()
        self.run_one(FakeOllama(self.reply), sender)
        self.assertEqual(sender.sent, [])
        self.assertEqual(self.job(2)["reason"], "pending_reconciliation")

    def test_crash_after_api_call_is_recovered_without_resend(self):
        self.inbound()
        with (
            self.db.transaction() as c
        ):  # proses mati setelah INSERT outbound, sebelum mencatat respons
            c.execute(
                "UPDATE jobs SET status='processing', attempts=1, lease_until=?",
                (int(time.time()) - 10,),
            )
            c.execute(
                "INSERT INTO outbound(job_id, customer_id, content_hash, status, created_at, updated_at) VALUES (1,'cust_synthetic_1',?, 'sending',?,?)",
                (
                    handover.content_hash(AI_TEXT),
                    int(time.time()) - 600,
                    int(time.time()) - 600,
                ),
            )
        sender = FakeSender()
        self.run_one(FakeOllama(self.reply), sender)  # lease kedaluwarsa: diklaim ulang
        self.assertEqual(sender.sent, [])  # TIDAK kirim ulang
        self.assertEqual(self.job()["reason"], "already_replied")
        self.assertEqual(reconcile.mark_stale_sending(self.db), 1)

        class Empty:
            def history(self, **_):
                return iter([])

        out = reconcile.reconcile_ambiguous(self.db, Empty(), give_up_after=60)
        self.assertEqual(out["failed"], 1)
        self.assertEqual(self.conv()["attention_reason"], "reply_not_delivered")


class AdminIndicator(HandoverBase):
    def test_handoff_is_flagged_for_admin_even_when_outbound_is_off(self):
        self.inbound("tolong hubungkan ke admin")
        self.run_one(FakeOllama(self.reply), FakeSender(), outbound_mode="off")
        c = self.conv()
        self.assertEqual(
            (c["needs_attention"], c["attention_reason"]), (1, "needs_human")
        )

    def test_handoff_text_does_not_promise_forwarding_or_timing(self):
        from customer_service.ai import rules

        low = rules.HANDOFF_TEXT.lower()
        self.assertNotIn("teruskan", low)
        self.assertNotIn("segera", low)
        self.assertIn("dicatat", low)

    def test_flag_exists_before_customer_is_told(self):
        self.inbound("tolong hubungkan ke admin")
        seen = {}

        def check():
            seen["flag"] = self.conv()["needs_attention"]

        self.run_one(
            FakeOllama(self.reply), HookedSender(check, SendResult("o1", "sent"))
        )
        self.assertEqual(seen["flag"], 1)

    def test_customer_waiting_while_paused_and_admin_resume_clears(self):
        self.inbound("tolong hubungkan ke admin")
        self.run_one(FakeOllama(self.reply), FakeSender())
        self.inbound("halo? masih ada orang?")
        self.assertEqual(self.conv()["needs_attention"], 1)
        with self.db.transaction() as c:
            manager.set_mode(
                self.db, c, "cust_synthetic_1", "ai", "admin_resume", "admin:cli"
            )
        self.assertEqual(self.conv()["needs_attention"], 0)

    def test_permanent_job_failure_flags_admin(self):
        self.inbound()
        for _ in range(4):
            with self.db.transaction() as c:
                c.execute("UPDATE jobs SET run_after=0")
            self.run_one(FakeOllama(up=False), FakeSender())
        self.assertEqual(self.job()["status"], "failed")
        self.assertTrue(self.conv()["attention_reason"].startswith("job_failed"))

    def test_attention_endpoint_ack_and_health_alarm(self):
        from fastapi.testclient import TestClient
        from unittest import mock
        from customer_service.app import create_app

        self.inbound("tolong hubungkan ke admin")
        self.run_one(FakeOllama(self.reply), FakeSender())
        ollama = mock.AsyncMock()
        ollama.available.return_value = True
        auth = {"authorization": f"Bearer {self.settings.admin_token}"}
        with TestClient(
            create_app(
                self.settings, ollama=ollama, sender=mock.Mock(), start_worker=False
            )
        ) as client:
            rows = client.get("/admin/attention", headers=auth).json()
            self.assertEqual([r["attention_reason"] for r in rows], ["needs_human"])
            self.assertNotIn(
                "attention_waiting", client.get("/health/ready").json()["alarms"]
            )
            with self.db.transaction() as c:
                c.execute("UPDATE conversations SET attention_at=attention_at-3600")
            ready = client.get("/health/ready").json()
            self.assertIn("attention_waiting", ready["alarms"])
            self.assertEqual(ready["attention_waiting"], 1)
            client.post("/admin/conversations/cust_synthetic_1/ack", headers=auth)
            self.assertEqual(client.get("/admin/attention", headers=auth).json(), [])


if __name__ == "__main__":
    import unittest

    unittest.main()


class IdleResume(HandoverBase):
    HOURS = 3600

    def take_over(self, **data):
        self.inbound()
        self.assertEqual(self.manual("m1", "adm1", **data), "takeover")
        self.assertEqual(self.conv()["mode"], "human_active")

    def age(self, seconds, human_only=False):
        """Mundurkan jam: pesan admin dan waktu perubahan mode dianggap terjadi `seconds` lalu."""
        then = int(time.time()) - seconds
        with self.db.transaction() as c:
            c.execute(
                "UPDATE messages SET ts=? WHERE direction='outbound' AND COALESCE(sender_type,'')!='ai'",
                (then,),
            )
            if not human_only:
                c.execute("UPDATE conversations SET mode_changed_at=?", (then,))

    def customer_writes(self, idle_hours=2):
        self.inbound("Bagaimana cara mengundang bot lagi?")
        # ingest memakai pengaturan lewat parameter, sama seperti webhook
        p = make_payload(
            "message_received.json", "late", "late1", content="Halo lagi, mau tanya"
        )
        return store.ingest_event(self.db, to_event(p), int(idle_hours * self.HOURS))

    def test_proven_admin_takeover_returns_to_ai_after_quiet_period(self):
        self.take_over(sender_type="business_app")
        self.assertEqual(self.conv()["mode_reason"], "admin:business_app")
        self.age(3 * self.HOURS)
        self.customer_writes(idle_hours=2)
        self.assertEqual(self.conv()["mode"], "ai")

    def test_returns_to_ai_after_admin_has_been_quiet_long_enough(self):
        self.take_over()  # payload tanpa sender_type: tercatat unverified_outbound
        self.age(3 * self.HOURS)
        self.customer_writes(idle_hours=2)
        conv = self.conv()
        self.assertEqual((conv["mode"], conv["mode_reason"]), ("ai", "idle_resume"))
        self.assertEqual(self.table("jobs")[-1]["status"], "queued")  # AI akan menjawab
        self.assertTrue(
            any(
                a["action"].endswith("human_active->ai")
                for a in self.table("audit_log")
            )
        )

    def test_stays_with_admin_while_still_recent(self):
        self.take_over()
        self.age(1 * self.HOURS)
        self.customer_writes(idle_hours=2)
        self.assertEqual(self.conv()["mode"], "human_active")
        self.assertEqual(self.table("jobs")[-1]["reason"], "mode_human_active")

    def test_a_newer_admin_message_restarts_the_clock(self):
        self.take_over()
        self.age(5 * self.HOURS)  # pengambilalihan lama
        self.manual("m2", "adm2")  # admin masih aktif baru saja
        self.customer_writes(idle_hours=2)
        self.assertEqual(self.conv()["mode"], "human_active")

    def test_zero_means_never(self):
        self.take_over()
        self.age(48 * self.HOURS)
        self.customer_writes(idle_hours=0)
        self.assertEqual(self.conv()["mode"], "human_active")

    def test_manual_pause_is_never_released_automatically(self):
        self.inbound()
        with self.db.transaction() as c:
            manager.set_mode(
                self.db, c, "cust_synthetic_1", "paused", "admin_pause", "cli"
            )
            c.execute(
                "UPDATE conversations SET mode_changed_at=?",
                (int(time.time()) - 99 * self.HOURS,),
            )
        self.customer_writes(idle_hours=2)
        self.assertEqual(self.conv()["mode"], "paused")

    def test_unattributable_outbound_is_released_the_same_way(self):
        self.inbound()
        with self.db.transaction() as c:
            manager.set_mode(
                self.db,
                c,
                "cust_synthetic_1",
                "human_active",
                "unverified_outbound",
                "system:webhook",
            )
            c.execute(
                "UPDATE conversations SET mode_changed_at=?",
                (int(time.time()) - 99 * self.HOURS,),
            )
        self.customer_writes(idle_hours=2)
        self.assertEqual(self.conv()["mode"], "ai")

    def test_ai_own_messages_do_not_hold_the_conversation_back(self):
        # Pesan AI sendiri (sender_type 'ai') tidak dihitung sebagai aktivitas admin.
        self.take_over()
        self.age(3 * self.HOURS)
        with self.db.transaction() as c:
            c.execute(
                "INSERT INTO messages(message_id, customer_id, direction, sender_type, message_type, content, status, ts, origin) "
                "VALUES ('ai_recent','cust_synthetic_1','outbound','ai','text','x','sent',?, 'ai')",
                (int(time.time()),),
            )
        self.customer_writes(idle_hours=2)
        self.assertEqual(self.conv()["mode"], "ai")


class IdleResumeOfSystemHold(HandoverBase):
    HOURS = 3600

    def hold(self):
        self.inbound("tolong hubungkan ke admin")
        with self.db.transaction() as c:
            manager.set_mode(
                self.db, c, "cust_synthetic_1", "paused", "needs_human", "system:ai"
            )
            manager.set_attention(c, "cust_synthetic_1", "needs_human")
            c.execute(
                "UPDATE conversations SET mode_changed_at=?",
                (int(time.time()) - 3 * self.HOURS,),
            )

    def write(self, hours):
        p = make_payload("message_received.json", "w1", "wm1", content="Halo lagi")
        return store.ingest_event(self.db, to_event(p), int(hours * self.HOURS))

    def test_hold_is_released_after_the_quiet_period_but_admin_still_sees_it(self):
        self.hold()
        self.write(2)
        conv = self.conv()
        self.assertEqual((conv["mode"], conv["mode_reason"]), ("ai", "idle_resume"))
        self.assertEqual(conv["needs_attention"], 1)  # permintaan manusia tidak hilang

    def test_hold_stays_before_the_quiet_period_ends(self):
        self.hold()
        self.write(5)
        self.assertEqual(self.conv()["mode"], "paused")
