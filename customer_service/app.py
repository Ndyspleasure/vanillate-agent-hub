from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from dataclasses import dataclass

from fastapi import FastAPI, Request, Response

from . import maintenance
from .ai.ollama_client import OllamaClient
from .api import admin, health, webhook
from .config import Settings
from .knowledge import retriever
from .queue import reconcile
from .queue.worker import Processor, run_forever
from .sambungan.client import SambunganClient
from .storage.database import Database

log = logging.getLogger("cs.app")
PUBLIC_PATHS = {"/webhooks/sambungan"}
TUNNEL_HEADERS = ("cf-ray", "cf-connecting-ip", "cf-visitor")


@dataclass
class CsState:
    settings: Settings
    db: Database
    ollama: OllamaClient
    sender: SambunganClient
    limiter: webhook.RateLimiter
    fail_limiter: webhook.RateLimiter


def create_app(
    settings: Settings | None = None,
    ollama=None,
    sender=None,
    start_worker: bool = True,
) -> FastAPI:
    settings = settings or Settings.from_env()
    settings.validate()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        db = Database(settings.db_path)
        db.initialize()
        settings.knowledge_dir.mkdir(parents=True, exist_ok=True)
        stats = retriever.reindex(db, settings.knowledge_dir)
        if stats["errors"]:
            log.warning("dokumen knowledge bermasalah: %d", len(stats["errors"]))
        oc = ollama or OllamaClient(
            settings.ollama_url,
            settings.ollama_model,
            settings.ollama_timeout,
            keep_alive=settings.ollama_keep_alive,
        )
        sc = sender or SambunganClient(
            settings.api_base, settings.api_key, settings.whatsapp_phone_number_id
        )
        app.state.cs = CsState(
            settings,
            db,
            oc,
            sc,
            webhook.RateLimiter(settings.rate_limit_per_minute),
            webhook.RateLimiter(30),
        )
        stop, task = asyncio.Event(), None
        if start_worker:

            def tick():
                if settings.api_key:
                    reconcile.mark_stale_sending(db)
                    reconcile.reconcile_history(db, sc)
                    reconcile.reconcile_ambiguous(db, sc)
                if settings.retention_days:
                    maintenance.purge_expired(db, settings.retention_days)

            task = asyncio.create_task(
                run_forever(
                    Processor(db, settings, oc, sc),
                    stop,
                    tick,
                    settings.reconcile_interval,
                )
            )
        try:
            yield
        finally:
            stop.set()
            if task:
                await asyncio.wait_for(task, timeout=15)
            await oc.close() if hasattr(oc, "close") else None
            sc.close() if hasattr(sc, "close") else None

    app = FastAPI(
        title="Vanillate Customer Service",
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )

    @app.middleware("http")
    async def tunnel_guard(request: Request, call_next):
        """Lapis kedua: lalu lintas lewat Cloudflare hanya boleh ke webhook, apa pun konfigurasi tunnel."""
        if request.url.path not in PUBLIC_PATHS and any(
            h in request.headers for h in TUNNEL_HEADERS
        ):
            return Response(status_code=404)
        return await call_next(request)

    app.include_router(webhook.router)
    app.include_router(health.router)
    app.include_router(admin.router)
    return app


def build() -> FastAPI:  # untuk uvicorn --factory
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    return create_app()
