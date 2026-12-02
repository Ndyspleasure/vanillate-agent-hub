from __future__ import annotations

import asyncio
import logging
import time

from ..ai import prompt, rules
from ..ai.ollama_client import OllamaUnavailable
from ..ai.response_schema import BadModelOutput, parse_and_validate
from ..conversations import handover, manager
from ..config import Settings
from ..knowledge import retriever
from ..sambungan.client import Ambiguous, RateLimited, Rejected, SambunganError
from ..storage.database import Database, now
from . import store

log = logging.getLogger("cs.worker")
BACKOFF = (30, 120, 600)
# Respons awal POST /messages/send: hanya "sent" yang terdokumentasi sebagai keberhasilan langsung.
# "delivered" dan "read" baru boleh dipakai sebagai bukti lewat Message History (lihat queue/reconcile.py).
SENT_STATUSES = {"sent"}
FAILED_STATUSES = {"failed", "error", "rejected", "undelivered"}


def classify_send(status) -> str:
    """Hanya "sent" pada respons awal yang dianggap berhasil. Kosong, null, dan status lain = tidak terkonfirmasi."""
    value = str(status or "").strip().lower()
    if value in SENT_STATUSES:
        return "sent"
    if value in FAILED_STATUSES:
        return "failed"
    return "unconfirmed"


class Processor:
    """Memproses satu job per panggilan. Semua gerbang kirim ada di `_deliver`."""

    def __init__(self, db: Database, settings: Settings, ollama, sender):
        self.db, self.s, self.ollama, self.sender = db, settings, ollama, sender

    async def process_one(self) -> bool:
        job = await asyncio.to_thread(
            store.claim_next,
            self.db,
            self.s.job_max_attempts,
            max(store.LEASE_SECONDS, int(self.s.ollama_timeout) + 120),
        )
        if job is None:
            return False
        t0 = time.monotonic()
        try:
            await self._handle(job)
        except Exception as exc:  # job tidak boleh hilang diam-diam
            log.error("job %s gagal tak terduga: %s", job["id"], type(exc).__name__)
            await asyncio.to_thread(self._retry, job["id"], "unexpected_error")
        log.info("job=%s selesai dalam %dms", job["id"], (time.monotonic() - t0) * 1000)
        return True

    def _retry(self, job_id: int, category: str, delay: int | None = None):
        with self.db.connect() as c:
            attempts = c.execute(
                "SELECT attempts FROM jobs WHERE id=?", (job_id,)
            ).fetchone()["attempts"]
        delay = (
            delay if delay is not None else BACKOFF[min(attempts - 1, len(BACKOFF) - 1)]
        )
        return store.retry_later(
            self.db, job_id, delay, category, self.s.job_max_attempts
        )

    async def _handle(self, job) -> None:
        jid, cid = job["id"], job["customer_id"]
        with self.db.connect() as c:
            conv = manager.get(c, cid)
            history = [
                {
                    **dict(r),
                    "content": rules.strip_disclaimer(
                        r["content"], self.s.ai_disclaimer
                    ),
                }
                for r in manager.recent_messages(c, cid, self.s.history_messages)
            ]
        if conv is None or conv["mode"] != "ai":
            return store.finish(
                self.db, jid, "skipped", f"mode_{conv['mode'] if conv else 'missing'}"
            )
        text = (job["content"] or "").strip()
        if job["has_media"] and not text:
            return await self._deliver(job, rules.MEDIA_TEXT, pause=None)
        if rules.wants_human(text):
            return await self._deliver(job, rules.HANDOFF_TEXT, pause="needs_human")
        if rules.is_greeting(text):
            return await self._deliver(job, rules.GREETING_TEXT, pause=None)
        hits = await asyncio.to_thread(
            retriever.search,
            self.db,
            text,
            self.s.retrieval_limit,
            self.s.knowledge_max_age_days,
        )
        if not hits:
            # Pertanyaan lanjutan ("kalau yang itu berapa lama?") tidak punya kata kunci sendiri:
            # coba lagi bersama pertanyaan pelanggan sebelumnya dalam riwayat percakapan yang sama.
            previous = next(
                (
                    m["content"]
                    for m in reversed(history[:-1])
                    if m["direction"] == "inbound" and (m["content"] or "").strip()
                ),
                None,
            )
            if previous:
                hits = await asyncio.to_thread(
                    retriever.search,
                    self.db,
                    f"{previous} {text}",
                    self.s.retrieval_limit,
                    self.s.knowledge_max_age_days,
                )
        if not hits:
            return await self._clarify_or_handoff(job, None, "needs_human:no_source")
        if not await self.ollama.available():
            await asyncio.to_thread(self._retry, jid, "ollama_unavailable")
            return
        t0 = time.monotonic()
        try:
            raw = await self.ollama.chat(
                prompt.build_messages(text, history[:-1], hits)
            )
        except OllamaUnavailable:
            await asyncio.to_thread(self._retry, jid, "ollama_unavailable")
            return
        llm_ms = int((time.monotonic() - t0) * 1000)
        try:
            answer = parse_and_validate(
                raw,
                {h.chunk_id for h in hits},
                prompt.context_text(hits),
                self.s.max_answer_chars,
            )
        except BadModelOutput as exc:
            log.warning("job=%s keluaran model ditolak: %s", jid, exc)
            return await self._deliver(
                job, rules.HANDOFF_TEXT, pause="needs_human:bad_output", llm_ms=llm_ms
            )
        if answer.needs_human:
            return await self._deliver(
                job, rules.HANDOFF_TEXT, pause="needs_human:model", llm_ms=llm_ms
            )
        if answer.clarify:
            return await self._clarify_or_handoff(
                job, answer.answer, "needs_human:unclear", llm_ms
            )
        await self._deliver(job, answer.answer, pause=None, llm_ms=llm_ms)

    def _clarifications_so_far(self, job) -> int:
        with self.db.connect() as c:
            rows = c.execute(
                "SELECT draft FROM jobs WHERE customer_id=? AND id<? AND draft IS NOT NULL "
                "ORDER BY id DESC LIMIT 6",
                (job["customer_id"], job["id"]),
            ).fetchall()
        return rules.clarification_count(r["draft"] for r in rows)

    async def _clarify_or_handoff(
        self, job, question: str | None, pause: str, llm_ms: int | None = None
    ) -> None:
        """Pesan tidak jelas: tanya balik dulu (terbatas), baru alihkan ke admin."""
        asked = await asyncio.to_thread(self._clarifications_so_far, job)
        if asked < self.s.max_clarifications:
            text = (
                question
                or rules.CLARIFY_TEXTS[min(asked, len(rules.CLARIFY_TEXTS) - 1)]
            )
            return await self._deliver(
                job, text, pause=None, llm_ms=llm_ms, clarify=True
            )
        await self._deliver(job, rules.HANDOFF_TEXT, pause=pause, llm_ms=llm_ms)

    # ---- gerbang kirim -------------------------------------------------
    def _flag(self, cid: str, reason: str) -> None:
        """Catat dulu bahwa admin perlu melihat percakapan, SEBELUM pelanggan diberi tahu apa pun."""
        with self.db.transaction() as c:
            conv = manager.get(c, cid)
            if conv is not None and conv["mode"] == "ai":
                manager.set_attention(c, cid, reason)

    async def _deliver(
        self,
        job,
        text: str,
        pause: str | None,
        llm_ms: int | None = None,
        clarify: bool = False,
    ) -> None:
        jid, cid = job["id"], job["customer_id"]
        full = rules.with_disclaimer(
            text, self.s.ai_disclaimer
        )  # teks yang benar-benar terkirim
        extra = {
            "model": self.ollama.model if llm_ms is not None else None,
            "llm_ms": llm_ms,
            "draft": (rules.CLARIFY_MARK + text) if clarify else text,
        }
        if pause:
            await asyncio.to_thread(self._flag, cid, pause)
        if self.s.outbound_mode == "off":
            return store.finish(self.db, jid, "skipped", "outbound_disabled", **extra)
        with self.db.transaction() as conn:
            conv = manager.get(conn, cid)
            reason = self._gate(conn, conv, jid, text)
            if reason is None:
                conn.execute(
                    "INSERT INTO outbound(job_id, customer_id, content_hash, status, created_at, updated_at) VALUES (?,?,?, 'sending',?,?)",
                    (jid, cid, handover.content_hash(full), now(), now()),
                )
        if reason:
            return store.finish(self.db, jid, "skipped", reason, **extra)
        try:
            result = await asyncio.to_thread(self.sender.send_text, cid, full)
        except RateLimited as exc:
            await asyncio.to_thread(self._end_unsent, jid, cid, None)
            await asyncio.to_thread(
                self._retry, jid, "rate_limited", int(exc.retry_after)
            )
            return
        except Rejected as exc:
            await asyncio.to_thread(self._end_unsent, jid, cid, "failed")
            status, why = (
                ("skipped", "window_closed")
                if "window" in exc.code.lower()
                else ("failed", f"rejected_{exc.code}"[:60])
            )
            return store.finish(self.db, jid, status, why, **extra)
        except (Ambiguous, SambunganError):
            # Hasil tidak pasti: JANGAN kirim ulang. Rekonsiliasi lewat riwayat.
            await asyncio.to_thread(self._mark_ambiguous, jid)
            return store.finish(self.db, jid, "failed", "send_ambiguous", **extra)
        verdict = classify_send(result.status)
        if verdict == "failed":  # API sendiri menyatakan gagal
            await asyncio.to_thread(self._end_unsent, jid, cid, "failed")
            await asyncio.to_thread(self._flag, cid, "delivery_failed")
            return store.finish(self.db, jid, "failed", "send_status_failed", **extra)
        if (
            verdict == "unconfirmed"
        ):  # status belum membuktikan pengiriman: jangan dicatat 'sent'
            outcome = await asyncio.to_thread(
                self._record_unconfirmed, job, result, full
            )
            reason = "delivery_failed" if outcome == "failed" else "send_unconfirmed"
            return store.finish(self.db, jid, "failed", reason, **extra)
        outcome = await asyncio.to_thread(
            self._record_sent, job, result.message_id, full, pause
        )
        if outcome == "failed":  # message.failed tiba lebih dulu daripada respons API
            return store.finish(self.db, jid, "failed", "delivery_failed", **extra)
        store.finish(self.db, jid, "sent", None, **extra)

    def _gate(self, conn, conv, jid: int, text: str) -> str | None:
        s = self.s
        if conv is None or conv["mode"] != "ai":
            return "mode_not_ai"
        if (
            s.outbound_mode == "allowlist"
            and (conv["phone"] or "").lstrip("+") not in s.allowlist
        ):
            return "not_allowlisted"
        if not manager.window_open(conv):
            return "window_closed"
        if not text or not text.strip() or len(text) > s.max_answer_chars:
            return "invalid_text"
        if conn.execute("SELECT 1 FROM outbound WHERE job_id=?", (jid,)).fetchone():
            return "already_replied"
        if handover.in_flight(conn, conv["customer_id"]):
            return "pending_reconciliation"  # ada pengiriman lain yang hasilnya belum pasti
        if conn.execute(
            "SELECT 1 FROM pending_outbound WHERE customer_id=?", (conv["customer_id"],)
        ).fetchone():
            return "unverified_outbound_pending"
        inbound_ts = conn.execute(
            "SELECT ts FROM messages m JOIN jobs j USING(message_id) WHERE j.id=?",
            (jid,),
        ).fetchone()["ts"]
        newer = conn.execute(
            "SELECT 1 FROM messages WHERE customer_id=? AND direction='outbound' AND ts>=? "
            "AND message_id NOT IN (SELECT message_id FROM outbound WHERE message_id IS NOT NULL)",
            (conv["customer_id"], inbound_ts),
        ).fetchone()
        if newer:
            return "business_replied"
        return None

    def _end_unsent(self, jid: int, cid: str, status: str | None):
        """API memastikan tidak ada pesan terkirim. Pesan keluar lain yang tiba selama itu bukan milik kita."""
        with self.db.transaction() as c:
            if status:
                c.execute(
                    "UPDATE outbound SET status=?, updated_at=? WHERE job_id=?",
                    (status, now(), jid),
                )
            else:
                c.execute(
                    "DELETE FROM outbound WHERE job_id=? AND status='sending'", (jid,)
                )
            handover.settle_pending(self.db, c, cid, set())

    def _mark_ambiguous(self, jid: int):
        with self.db.transaction() as c:
            c.execute(
                "UPDATE outbound SET status='ambiguous', updated_at=? WHERE job_id=?",
                (now(), jid),
            )

    def _record_unconfirmed(self, job, result, text: str) -> str:
        """API menjawab dengan status selain terkirim. Simpan id, tandai ambigu, biarkan rekonsiliasi memutuskan."""
        cid = job["customer_id"]
        with self.db.transaction() as c:
            failed_early = c.execute(
                "SELECT 1 FROM failed_messages WHERE message_id=?", (result.message_id,)
            ).fetchone()
            c.execute(
                "UPDATE outbound SET message_id=?, status=?, updated_at=? WHERE job_id=?",
                (
                    result.message_id,
                    "failed" if failed_early else "ambiguous",
                    now(),
                    job["id"],
                ),
            )
            c.execute(
                "INSERT OR IGNORE INTO messages(message_id, customer_id, direction, sender_type, message_type, content, status, ts, origin) "
                "VALUES (?,?, 'outbound','ai','text',?, ?,?, 'ai')",
                (
                    result.message_id,
                    cid,
                    text,
                    "failed" if failed_early else "unconfirmed",
                    now(),
                ),
            )
            handover.settle_pending(self.db, c, cid, {result.message_id})
            if (
                failed_early
            ):  # message.failed tiba lebih dulu: tidak pernah menjadi sent
                manager.set_attention(c, cid, "delivery_failed")
                return "failed"
            return "unconfirmed"

    def _record_sent(self, job, message_id: str, text: str, pause: str | None) -> str:
        cid = job["customer_id"]
        with self.db.transaction() as c:
            if c.execute(
                "SELECT 1 FROM failed_messages WHERE message_id=?", (message_id,)
            ).fetchone():
                # message.failed sudah tiba sebelum respons API: jangan pernah menimpa menjadi 'sent'
                c.execute(
                    "UPDATE outbound SET message_id=?, status='failed', updated_at=? WHERE job_id=?",
                    (message_id, now(), job["id"]),
                )
                c.execute(
                    "INSERT OR IGNORE INTO messages(message_id, customer_id, direction, sender_type, message_type, content, status, ts, origin) "
                    "VALUES (?,?, 'outbound','ai','text',?, 'failed',?, 'ai')",
                    (message_id, cid, text, now()),
                )
                handover.settle_pending(self.db, c, cid, {message_id})
                manager.set_attention(c, cid, "delivery_failed")
                return "failed"
            c.execute(
                "UPDATE outbound SET message_id=?, status='sent', updated_at=? WHERE job_id=?",
                (message_id, now(), job["id"]),
            )
            c.execute(
                "INSERT OR IGNORE INTO messages(message_id, customer_id, direction, sender_type, message_type, content, status, ts, origin) "
                "VALUES (?,?, 'outbound','ai','text',?, 'sent',?, 'ai')",
                (message_id, cid, text, now()),
            )
            manager.touch_outbound(c, cid, now())
            handover.settle_pending(self.db, c, cid, {message_id})
            conv = manager.get(c, cid)
            if pause and conv["mode"] == "ai":
                manager.set_mode(self.db, c, cid, "paused", pause, "system:ai")
            self.db.checkpoint_set(c, "last_reply_at", str(now()))
            return "sent"


async def run_forever(
    proc: Processor, stop: asyncio.Event, reconcile_cb=None, interval: int = 300
) -> None:
    last_reconcile = 0.0
    sem = asyncio.Semaphore(max(1, proc.s.ollama_concurrency))
    while not stop.is_set():
        if reconcile_cb and time.monotonic() - last_reconcile >= interval:
            last_reconcile = time.monotonic()
            try:
                await asyncio.to_thread(reconcile_cb)
            except Exception as exc:
                log.warning("rekonsiliasi gagal: %s", type(exc).__name__)
        try:
            async with sem:
                worked = await proc.process_one()
        except Exception as exc:
            log.error("loop worker: %s", type(exc).__name__)
            worked = False
        if not worked:
            try:
                await asyncio.wait_for(stop.wait(), timeout=2.0)
            except asyncio.TimeoutError:
                pass
