from __future__ import annotations

import hmac

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool

from ..conversations import manager
from ..knowledge import retriever
from .. import maintenance

router = APIRouter(prefix="/admin")


def require_admin(request: Request) -> str:
    app = request.app.state.cs
    token = app.settings.admin_token
    supplied = request.headers.get("authorization", "")
    if (
        not token
        or not supplied.startswith("Bearer ")
        or not hmac.compare_digest(supplied[7:], token)
    ):
        raise HTTPException(status_code=401)
    return "admin:api"


@router.get("/attention")
def attention(request: Request, actor: str = Depends(require_admin)):
    """Antrean percakapan yang butuh admin. Inilah indikator 'pelanggan butuh bantuan'."""
    with request.app.state.cs.db.connect() as c:
        rows = c.execute(
            "SELECT customer_id, mode, attention_reason, attention_at, "
            "CASE WHEN phone IS NULL THEN NULL ELSE substr(phone,1,4)||'****'||substr(phone,-2) END AS phone_masked "
            "FROM conversations WHERE needs_attention=1 ORDER BY attention_at"
        ).fetchall()
    return [dict(r) for r in rows]


@router.post("/conversations/{customer_id}/ack")
def acknowledge(
    customer_id: str, request: Request, actor: str = Depends(require_admin)
):
    """Admin menandai sudah melihat. Tidak mengubah mode AI."""
    app = request.app.state.cs
    with app.db.transaction() as c:
        if manager.get(c, customer_id) is None:
            raise HTTPException(status_code=404)
        manager.clear_attention(c, customer_id)
        app.db.audit(c, actor, "attention_ack", customer_id)
    return {"customer_id": customer_id, "acknowledged": True}


@router.get("/conversations")
def conversations(request: Request, actor: str = Depends(require_admin)):
    with request.app.state.cs.db.connect() as c:
        rows = c.execute(
            "SELECT customer_id, mode, mode_reason, mode_changed_at, needs_attention, attention_reason, last_inbound_at, last_outbound_at, "
            "CASE WHEN phone IS NULL THEN NULL ELSE substr(phone,1,4)||'****'||substr(phone,-2) END AS phone_masked "
            "FROM conversations ORDER BY COALESCE(last_inbound_at,0) DESC LIMIT 200"
        ).fetchall()
    return [dict(r) for r in rows]


def _set(request: Request, customer_id: str, mode: str, reason: str, actor: str):
    app = request.app.state.cs
    with app.db.transaction() as c:
        if manager.get(c, customer_id) is None:
            raise HTTPException(status_code=404)
        changed = manager.set_mode(app.db, c, customer_id, mode, reason, actor)
    return {"customer_id": customer_id, "mode": mode, "changed": changed}


@router.post("/conversations/{customer_id}/pause")
def pause(customer_id: str, request: Request, actor: str = Depends(require_admin)):
    return _set(request, customer_id, "paused", "admin_pause", actor)


@router.post("/conversations/{customer_id}/resume")
def resume(customer_id: str, request: Request, actor: str = Depends(require_admin)):
    return _set(request, customer_id, "ai", "admin_resume", actor)


@router.post("/knowledge/reindex")
async def reindex(request: Request, actor: str = Depends(require_admin)):
    app = request.app.state.cs
    return await run_in_threadpool(
        retriever.reindex, app.db, app.settings.knowledge_dir
    )


@router.delete("/customers/{customer_id}")
def delete_customer(
    customer_id: str, request: Request, actor: str = Depends(require_admin)
):
    return maintenance.delete_customer(request.app.state.cs.db, customer_id, actor)


@router.get("/customers/{customer_id}/export")
def export_customer(
    customer_id: str, request: Request, actor: str = Depends(require_admin)
):
    data = maintenance.export_customer(request.app.state.cs.db, customer_id, actor)
    if data is None:
        raise HTTPException(status_code=404)
    return data
