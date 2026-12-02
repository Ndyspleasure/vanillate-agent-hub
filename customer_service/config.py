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
    ollama_timeout: float = 120.0
    ollama_concurrency: int = 1
    max_body_bytes: int = 64 * 1024
    rate_limit_per_minute: int = 300
    retrieval_limit: int = 5
    max_answer_chars: int = 1000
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

    @property
    def db_path(self) -> Path:
        return self.data_dir / "support.sqlite3"

    @property
    def knowledge_dir(self) -> Path:
        return self.data_dir / "knowledge"

    @property
    def backup_dir(self) -> Path:
        return self.data_dir / "backups"

    @classmethod
    def from_env(cls) -> "Settings":
        data_dir = Path(os.environ.get("CS_DATA_DIR", "data/customer-service"))
        load_env_file(data_dir / ".env")
        mode = os.environ.get("CS_OUTBOUND_MODE", "off")
        if mode not in OUTBOUND_MODES:
            raise ValueError(f"CS_OUTBOUND_MODE harus salah satu dari {OUTBOUND_MODES}")
        retention = os.environ.get("CS_RETENTION_DAYS")
        allow = os.environ.get("CS_ALLOWLIST", "")
        return cls(
            data_dir=data_dir,
            host=os.environ.get("CS_HOST", "127.0.0.1"),
            port=_int("CS_PORT", 8090),
            webhook_secret=os.environ.get("CS_SAMBUNGAN_WEBHOOK_SECRET", ""),
            api_key=os.environ.get("CS_SAMBUNGAN_API_KEY", ""),
            api_base=os.environ.get("CS_SAMBUNGAN_API_BASE", cls.api_base),
            whatsapp_phone_number_id=os.environ.get("CS_WHATSAPP_PHONE_NUMBER_ID", ""),
            admin_token=os.environ.get("CS_ADMIN_TOKEN", ""),
            ollama_url=os.environ.get("CS_OLLAMA_URL", cls.ollama_url),
            ollama_model=os.environ.get("CS_OLLAMA_MODEL", ""),
            ollama_timeout=float(os.environ.get("CS_OLLAMA_TIMEOUT", "120")),
            ollama_concurrency=_int("CS_OLLAMA_CONCURRENCY", 1),
            max_body_bytes=_int("CS_MAX_BODY_BYTES", cls.max_body_bytes),
            rate_limit_per_minute=_int(
                "CS_RATE_LIMIT_PER_MINUTE", cls.rate_limit_per_minute
            ),
            retrieval_limit=_int("CS_RETRIEVAL_LIMIT", 5),
            max_answer_chars=_int("CS_MAX_ANSWER_CHARS", 1000),
            outbound_mode=mode,
            allowlist=frozenset(
                p.strip().lstrip("+") for p in allow.split(",") if p.strip()
            ),
            retention_days=int(retention) if retention else None,
            reconcile_interval=_int("CS_RECONCILE_INTERVAL", 300),
        )
