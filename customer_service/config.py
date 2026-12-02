"""Konfigurasi Customer Service. Rahasia hanya dari environment atau berkas lokal di luar Git."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

OUTBOUND_MODES = ("off", "allowlist", "live")


def load_env_file(path: Path) -> None:
    """Muat KEY=VALUE ke os.environ tanpa menimpa variabel yang sudah ada."""
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def _int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    return int(raw) if raw not in (None, "") else default


@dataclass(frozen=True)
class Settings:
    data_dir: Path = Path("data/customer-service")
    host: str = "127.0.0.1"
    port: int = 8090
    webhook_secret: str = field(default="", repr=False)
    api_key: str = field(default="", repr=False)
    api_base: str = "https://api.sambungan.com/api/v1/public"
    whatsapp_phone_number_id: str = ""
    admin_token: str = field(default="", repr=False)
    ollama_url: str = "http://127.0.0.1:11434"
    ollama_model: str = ""
    ollama_timeout: float = 600.0
    ollama_keep_alive: str = "30m"
    ollama_concurrency: int = 1
    max_body_bytes: int = 64 * 1024
    rate_limit_per_minute: int = 300
    retrieval_limit: int = 5
    max_answer_chars: int = 1000
    human_idle_resume_hours: float = 2.0  # 0 = tidak pernah kembali otomatis
    max_clarifications: int = 2  # 0 = langsung alihkan ke admin bila tidak jelas
    ai_disclaimer: str = "Jawaban ini dibuat oleh AI, dapat menyebabkan kesalahan."
    history_messages: int = 6
    job_max_attempts: int = 4
    outbound_mode: str = (
        "off"  # off | allowlist | live. Bawaan mati sampai Founder setuju.
    )
    allowlist: frozenset[str] = (
        frozenset()
    )  # nomor E.164 tanpa plus, hanya untuk mode allowlist
    retention_days: int | None = None  # None = penghapusan otomatis mati
    reconcile_interval: int = 300
    knowledge_max_age_days: int = (
        90  # dokumen yang terakhir diverifikasi lebih lama tidak dipakai menjawab
    )
    attention_alarm_minutes: int = 15
    backup_keep: int = 7
    live_approval: str = field(default="", repr=False)  # wajib terisi untuk mode live
    capture_dir: Path | None = (
        None  # bila diisi: simpan bentuk payload TERSANITASI untuk fixture nyata
    )
    # Nama header x-sambungan-... yang sudah diperiksa Founder dan boleh dipertahankan di tangkapan.
    capture_allow_headers: frozenset[str] = frozenset()

    @property
    def db_path(self) -> Path:
        return self.data_dir / "support.sqlite3"

    @property
    def knowledge_dir(self) -> Path:
        return self.data_dir / "knowledge"

    @property
    def backup_dir(self) -> Path:
        return self.data_dir / "backups"

    def validate(self) -> None:
        """Tolak konfigurasi berbahaya sebelum layanan menerima apa pun."""
        if self.outbound_mode not in OUTBOUND_MODES:
            raise ValueError(f"outbound_mode harus salah satu dari {OUTBOUND_MODES}")
        if self.retention_days is not None and self.retention_days < 1:
            raise ValueError("CS_RETENTION_DAYS harus bilangan bulat >= 1")
        from .sanitize import SAFE_HEADER_NAME

        bad = [
            h for h in self.capture_allow_headers if not SAFE_HEADER_NAME.fullmatch(h)
        ]
        if bad:
            raise ValueError(
                "CS_CAPTURE_ALLOW_HEADERS hanya boleh berisi nama x-sambungan-... berhuruf saja"
            )
        if self.admin_token and len(self.admin_token) < 16:
            raise ValueError("CS_ADMIN_TOKEN minimal 16 karakter")
        if self.host not in ("127.0.0.1", "localhost", "::1"):
            raise ValueError(
                "CS_HOST harus loopback; jangan membuka layanan ke jaringan"
            )
        if not self.ai_disclaimer.strip() or len(self.ai_disclaimer) > 200:
            raise ValueError("CS_AI_DISCLAIMER wajib terisi dan maksimal 200 karakter")
        if not 0 <= self.human_idle_resume_hours <= 720:
            raise ValueError("CS_HUMAN_IDLE_RESUME_HOURS harus 0 sampai 720 (0 = mati)")
        if not 0 <= self.max_clarifications <= 5:
            raise ValueError("CS_MAX_CLARIFICATIONS harus 0 sampai 5")
        if not 2 <= self.history_messages <= 21:
            raise ValueError(
                "CS_HISTORY_MESSAGES harus 2 sampai 21 (pesan terbaru + riwayat sebelumnya)"
            )
        if self.ollama_timeout < 30:
            raise ValueError("CS_OLLAMA_TIMEOUT minimal 30 detik")
        if (
            self.ollama_concurrency < 1
            or self.job_max_attempts < 1
            or self.knowledge_max_age_days < 1
        ):
            raise ValueError("batas numerik harus >= 1")
        resolved = self.data_dir.resolve()
        if resolved.name == "state" or (resolved / "hub.sqlite3").exists():
            raise ValueError(
                "CS_DATA_DIR tidak boleh menunjuk ke folder database Agent Hub"
            )
        if self.outbound_mode != "off":
            if not (self.webhook_secret and self.api_key):
                raise ValueError(
                    "mode outbound selain off butuh webhook secret dan API key"
                )
            if self.outbound_mode == "allowlist" and not self.allowlist:
                raise ValueError("mode allowlist butuh CS_ALLOWLIST yang tidak kosong")
            if self.outbound_mode == "live" and not self.live_approval:
                raise ValueError(
                    "mode live butuh CS_LIVE_APPROVAL (persetujuan Founder tercatat)"
                )

    @classmethod
    def from_env(cls) -> "Settings":
        data_dir = Path(os.environ.get("CS_DATA_DIR", "data/customer-service"))
        load_env_file(data_dir / ".env")
        mode = os.environ.get("CS_OUTBOUND_MODE", "off")
        retention = os.environ.get("CS_RETENTION_DAYS")
        allow = os.environ.get("CS_ALLOWLIST", "")
        capture = os.environ.get("CS_CAPTURE_DIR")
        settings = cls(
            data_dir=data_dir,
            knowledge_max_age_days=_int("CS_KNOWLEDGE_MAX_AGE_DAYS", 90),
            attention_alarm_minutes=_int("CS_ATTENTION_ALARM_MINUTES", 15),
            backup_keep=_int("CS_BACKUP_KEEP", 7),
            live_approval=os.environ.get("CS_LIVE_APPROVAL", ""),
            capture_dir=Path(capture) if capture else None,
            capture_allow_headers=frozenset(
                h.strip().lower()
                for h in os.environ.get("CS_CAPTURE_ALLOW_HEADERS", "").split(",")
                if h.strip()
            ),
            host=os.environ.get("CS_HOST", "127.0.0.1"),
            port=_int("CS_PORT", 8090),
            webhook_secret=os.environ.get("CS_SAMBUNGAN_WEBHOOK_SECRET", ""),
            api_key=os.environ.get("CS_SAMBUNGAN_API_KEY", ""),
            api_base=os.environ.get("CS_SAMBUNGAN_API_BASE", cls.api_base),
            whatsapp_phone_number_id=os.environ.get("CS_WHATSAPP_PHONE_NUMBER_ID", ""),
            admin_token=os.environ.get("CS_ADMIN_TOKEN", ""),
            ollama_url=os.environ.get("CS_OLLAMA_URL", cls.ollama_url),
            ollama_model=os.environ.get("CS_OLLAMA_MODEL", ""),
            ollama_timeout=float(os.environ.get("CS_OLLAMA_TIMEOUT", "600")),
            ollama_keep_alive=os.environ.get("CS_OLLAMA_KEEP_ALIVE", "30m"),
            ollama_concurrency=_int("CS_OLLAMA_CONCURRENCY", 1),
            max_body_bytes=_int("CS_MAX_BODY_BYTES", cls.max_body_bytes),
            rate_limit_per_minute=_int(
                "CS_RATE_LIMIT_PER_MINUTE", cls.rate_limit_per_minute
            ),
            retrieval_limit=_int("CS_RETRIEVAL_LIMIT", 5),
            history_messages=_int("CS_HISTORY_MESSAGES", 6),
            human_idle_resume_hours=float(
                os.environ.get("CS_HUMAN_IDLE_RESUME_HOURS") or 2
            ),
            max_clarifications=_int("CS_MAX_CLARIFICATIONS", 2),
            max_answer_chars=_int("CS_MAX_ANSWER_CHARS", 1000),
            ai_disclaimer=os.environ.get("CS_AI_DISCLAIMER", "").strip()
            or cls.ai_disclaimer,
            outbound_mode=mode,
            allowlist=frozenset(
                p.strip().lstrip("+") for p in allow.split(",") if p.strip()
            ),
            retention_days=int(retention) if retention else None,
            reconcile_interval=_int("CS_RECONCILE_INTERVAL", 300),
        )
        settings.validate()
        return settings
