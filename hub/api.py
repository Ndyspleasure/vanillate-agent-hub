"""Single-instance Hub API. One transaction owns each domain mutation and its audit."""

import asyncio
import secrets
import sqlite3
import time
from collections import deque
from contextlib import asynccontextmanager, suppress

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, RedirectResponse, StreamingResponse

from . import dashboard, sessions, watch

from .models import Authority, Event, Id, Link, Project, Resource, Result, Review
from .store import audit, database, digest, initialize, now


@asynccontextmanager
async def lifespan(app):
    initialize()
    task = asyncio.create_task(watch.monitor())
    try:
        yield
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
windows = {}


@app.middleware("http")
async def guard(request: Request, call_next):
    if request.method == "GET":
        if request.url.path in ("/", "/dashboard"):
            return RedirectResponse("/dashboard/")
        if request.url.path == "/dashboard/":
            return dashboard.shell()
        if request.url.path in dashboard.ASSETS:
            return dashboard.asset(request.url.path)
    auth = request.headers.get("authorization", "")
    with database() as db:
        identity = (
            db.execute(
                "SELECT id,role,scope FROM identities WHERE digest=?",
                (digest(auth[7:]),),
            ).fetchone()
            if auth.startswith("Bearer ")
            else None
        )
        if not auth and (
            request.method == "GET"
            or (request.method == "DELETE" and request.url.path == "/session")
        ):
            cookie = request.cookies.get(sessions.COOKIE)
            if cookie:
                identity = sessions.identity(db, cookie)
    if not identity:
        return JSONResponse({"detail": "Authentication required"}, 401)
    request.state.actor = dict(identity)
    t = time.monotonic()
    window = windows.setdefault(identity["id"], deque())
    while window and window[0] < t - 60:
        window.popleft()
    if len(window) >= 120:
        return JSONResponse(
            {"detail": "Rate limit"}, 429, headers={"Retry-After": "60"}
        )
    window.append(t)
    if request.method == "POST":
        size = request.headers.get("content-length", "")
        if (
            not size.isdecimal()
            or len(size) > 5
            or int(size) > 8192
            or "transfer-encoding" in request.headers
        ):
            return JSONResponse(
                {"detail": "Fixed body size up to 8192 bytes required"}, 413
            )
    return await call_next(request)


@app.exception_handler(RequestValidationError)
async def invalid(request, exc):
    return JSONResponse({"detail": "Invalid request fields"}, 422)


@app.exception_handler(sqlite3.IntegrityError)
async def integrity(request, exc):
    return JSONResponse({"detail": "Duplicate or missing reference"}, 409)


def access(*roles):
    def check(request: Request):
        actor = request.state.actor
        project = request.path_params.get("p")
        if (
            actor["role"] not in roles
            or project
            and actor["scope"] not in ("*", project)
        ):
            raise HTTPException(403)
        return actor["id"]

    return Depends(check)


founder = access("founder")
read = access("founder", "reader")
worker = access("indexer")


def rows(db, sql, args):
    return [dict(r) for r in db.execute(sql, args)]


@app.get("/api/computer-status")
def computer_status(actor=read):
    return JSONResponse(
        {"service": "vanillate-local-hub", "status": "online", "checked_at": now()},
        headers={"Cache-Control": "private, no-store"},
    )


@app.get("/portals")
def admin_portals(actor=read):
    return JSONResponse(
        dashboard.portals(),
        headers={"Cache-Control": "private, no-store"},
    )


@app.post("/projects", status_code=201)
def project(data: Project, request: Request, actor=founder):
    if request.state.actor["scope"] not in ("*", data.id):
        raise HTTPException(403)
    with database() as db:
        db.execute("INSERT INTO projects VALUES(?,?)", (data.id, data.name))
        audit(db, data.id, actor, "project.register", data.id)
    return data


@app.get("/projects")
def projects(request: Request, actor=read):
    scope = request.state.actor["scope"]
    with database() as db:
        return rows(
            db, "SELECT * FROM projects WHERE ?='*' OR id=? ORDER BY id", (scope, scope)
        )


@app.post("/projects/{p}/resources", status_code=201)
def resource(p: Id, data: Resource, actor=founder):
    with database() as db:
        db.execute(
            "INSERT INTO resources VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (
                p,
                data.id,
                data.kind,
                data.name,
                data.locator,
                data.summary,
                data.authority,
                data.source,
                now(),
                data.provider,
                data.environment,
            ),
        )
        audit(db, p, actor, "resource.register", data.id)
    return {"id": data.id}


@app.post("/projects/{p}/links", status_code=201)
def link(p: Id, data: Link, actor=founder):
    with database() as db:
        db.execute(
            "INSERT INTO links VALUES(?,?,?,?,?,?)",
            (p, data.origin, data.target, data.kind, data.evidence, now()),
        )
        audit(db, p, actor, "link.register", f"{data.origin}/{data.kind}/{data.target}")
    return data


@app.post("/projects/{p}/events")
def ingest(p: Id, data: Event, actor=access("emitter", "founder")):
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        prior = db.execute(
            "SELECT * FROM events WHERE project=? AND actor=? AND external_id=?",
            (p, actor, data.external_id),
        ).fetchone()
        if prior:
            if any(prior[k] != v for k, v in data.model_dump().items()):
                raise HTTPException(409, "Event key reused with different evidence")
            return {"event": prior["id"]}
        event = db.execute(
            """INSERT INTO events(project,resource,actor,external_id,kind,version,observed)
                              VALUES(?,?,?,?,?,?,?)""",
            (p, data.resource, actor, data.external_id, data.kind, data.version, now()),
        ).lastrowid
        db.execute("INSERT INTO jobs(event) VALUES(?)", (event,))
        audit(db, p, actor, "event.queue", event)
    return {"event": event}


@app.post("/projects/{p}/claim")
def claim(p: Id, actor=worker):
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        expired = rows(
            db,
            """SELECT event FROM jobs JOIN events ON id=event WHERE project=?
                          AND status='leased' AND expires<=? AND attempts>=3""",
            (p, now()),
        )
        for item in expired:
            db.execute(
                "UPDATE jobs SET status='failed',lease=NULL WHERE event=?",
                (item["event"],),
            )
            audit(db, p, actor, "job.exhausted", item["event"])
        job = db.execute(
            """SELECT e.id AS event,e.kind,e.version,e.resource,e.observed,r.locator,r.summary,
                         (SELECT old.version FROM events old WHERE old.project=e.project
                          AND old.resource=e.resource AND old.id<e.id ORDER BY old.id DESC LIMIT 1)
                         AS previous_version
                         FROM jobs j JOIN events e ON e.id=j.event
                         JOIN resources r ON r.project=e.project AND r.id=e.resource
                         WHERE e.project=? AND (status='queued' OR (status='leased' AND expires<=?))
                         ORDER BY e.id LIMIT 1""",
            (p, now()),
        ).fetchone()
        if not job:
            return None
        lease = secrets.token_hex(24)
        db.execute(
            """UPDATE jobs SET status='leased', owner=?,lease=?,expires=?,attempts=attempts+1
                      WHERE event=?""",
            (actor, lease, now() + 180, job["event"]),
        )
        audit(db, p, actor, "job.claim", job["event"])
    return {**dict(job), "lease": lease}


@app.post("/projects/{p}/jobs/{event}/proposal", status_code=201)
def propose(p: Id, event: int, data: Result, actor=worker):
    with database() as db:
        changed = db.execute(
            """UPDATE jobs SET status='proposed',lease=NULL WHERE event=?
                              AND event IN (SELECT id FROM events WHERE project=?) AND status='leased'
                              AND lease=? AND owner=? AND expires>?""",
            (event, p, data.lease, actor, now()),
        ).rowcount
        if not changed:
            raise HTTPException(409, "Lease unavailable")
        db.execute(
            "INSERT INTO proposals(event,summary,model,author,created) VALUES(?,?,?,?,?)",
            (event, data.summary, data.model, actor, now()),
        )
        audit(db, p, actor, "proposal.submit", event)
    return {"event": event}


@app.get("/projects/{p}/jobs")
def jobs(p: Id, actor=read):
    with database() as db:
        return rows(
            db,
            """SELECT e.*,j.status,j.attempts,j.expires,j.owner,s.summary,s.model,s.decision
                    FROM events e JOIN jobs j ON j.event=e.id LEFT JOIN proposals s ON s.event=e.id
                    WHERE project=? ORDER BY e.id DESC LIMIT 100""",
            (p,),
        )


@app.post("/projects/{p}/jobs/{event}/review")
def review(p: Id, event: int, data: Review, actor=founder):
    with database() as db:
        changed = db.execute(
            """UPDATE proposals SET decision=?,reviewer=?,reviewed=?
                             WHERE event=? AND event IN (SELECT id FROM events WHERE project=?)
                             AND decision IS NULL""",
            (data.decision, actor, now(), event, p),
        ).rowcount
        if not changed:
            raise HTTPException(409, "No pending proposal")
        db.execute("UPDATE jobs SET status=? WHERE event=?", (data.decision, event))
        audit(db, p, actor, "proposal." + data.decision, event)
    return data


@app.get("/projects/{p}/audit")
def history(p: Id, actor=founder):
    with database() as db:
        return rows(
            db, "SELECT * FROM audit WHERE project=? ORDER BY id DESC LIMIT 100", (p,)
        )


def _rank_resources(
    candidates: list[dict],
    query: str,
    limit: int = 5,
    kind: str | None = None,
    authority: str | None = None,
) -> list[dict]:
    phrase = " ".join(query.casefold().split())
    terms = list(dict.fromkeys(phrase.split()))
    if not terms:
        return []
    full_matches: list[tuple[int, str, dict]] = []
    partial_matches: list[tuple[int, int, str, dict]] = []
    for item in candidates:
        if kind and item.get("kind") != kind:
            continue
        if authority and item.get("authority") != authority:
            continue
        rid = str(item.get("id", "")).casefold()
        name = str(item.get("name", "")).casefold()
        locator = str(item.get("locator", "")).casefold()
        summary = str(item.get("summary", "")).casefold()
        source = str(item.get("source", "")).casefold()
        rkind = str(item.get("kind", "")).casefold()
        rauth = str(item.get("authority", "")).casefold()
        haystack = f"{rid} {name} {locator} {summary} {source} {rkind} {rauth}"
        matched = [term for term in terms if term in haystack]
        if not matched:
            continue
        score = 0
        if rid == phrase:
            score += 120
        if name == phrase:
            score += 90
        if phrase in rid or phrase in name or phrase in locator:
            score += 50
        elif phrase in summary or phrase in source:
            score += 30
        for term in matched:
            if term in rid:
                score += 16
            if term in name:
                score += 12
            if term in locator:
                score += 10
            if term in summary:
                score += 6
            if term in source or term in rkind or term in rauth:
                score += 4
        if len(matched) == len(terms):
            full_matches.append((-score, rid, item))
        else:
            partial_matches.append((-len(matched), -score, rid, item))
    if full_matches:
        full_matches.sort(key=lambda entry: (entry[0], entry[1]))
        return [entry[2] for entry in full_matches[:limit]]
    if len(terms) > 1 and partial_matches:
        partial_matches.sort(key=lambda entry: (entry[0], entry[1], entry[2]))
        return [entry[3] for entry in partial_matches[:limit]]
    return []


def _hydrate_resource(
    db,
    p: str,
    fact: dict,
    *,
    change_limit: int = 2,
    link_limit: int = 5,
    inference_limit: int = 2,
    include_direction: bool = False,
) -> dict:
    key = (p, fact["id"])
    fact["changes"] = rows(
        db,
        """SELECT id,kind,version,observed,actor FROM events
                            WHERE project=? AND resource=? ORDER BY id DESC LIMIT ?""",
        (*key, change_limit),
    )
    fact["freshness"] = "needs_review" if fact["changes"] else "as_registered"
    fact["validation"] = "observed"
    if include_direction:
        fact["links"] = rows(
            db,
            """SELECT l.kind,l.origin,l.target,
                             CASE WHEN l.origin=? THEN 'outgoing' ELSE 'incoming' END AS direction,
                             r.id AS related_id,r.name AS related_name,r.locator AS related_locator,
                             s.locator AS evidence,l.observed
                             FROM links l JOIN resources s
                             ON s.project=l.project AND s.id=l.evidence JOIN resources r
                             ON r.project=l.project AND r.id=CASE WHEN l.origin=? THEN l.target ELSE l.origin END
                             WHERE l.project=? AND (l.origin=? OR l.target=?)
                             ORDER BY l.origin,l.target,l.kind LIMIT ?""",
            (key[1], key[1], *key, key[1], link_limit),
        )
    else:
        fact["links"] = rows(
            db,
            """SELECT l.kind,l.origin,l.target,r.locator AS related_locator,
                             s.locator AS evidence,l.observed FROM links l JOIN resources s
                             ON s.project=l.project AND s.id=l.evidence JOIN resources r
                             ON r.project=l.project AND r.id=CASE WHEN l.origin=? THEN l.target ELSE l.origin END
                             WHERE l.project=? AND (l.origin=? OR l.target=?)
                             ORDER BY l.origin,l.target,l.kind LIMIT ?""",
            (key[1], *key, key[1], link_limit),
        )
    fact["inferences"] = rows(
        db,
        """SELECT event,summary,model,author,created,reviewer,reviewed,
                               version,'inferred' AS validation,'OLLAMA_OBSERVATION' AS authority
                               FROM proposals JOIN events ON events.id=event WHERE project=? AND resource=?
                               AND decision='accepted' ORDER BY event DESC LIMIT ?""",
        (*key, inference_limit),
    )
    return fact


@app.get("/projects/{p}/context")
def context(
    p: Id,
    q: str = Query(min_length=1, max_length=100),
    limit: int = Query(default=5, ge=1, le=25),
    kind: Id | None = None,
    authority: Authority | None = None,
    actor=read,
):
    cleaned = q.strip()
    if not cleaned:
        raise HTTPException(422, "Query must not be blank")
    with database() as db:
        db.execute("BEGIN")
        if not db.execute("SELECT 1 FROM projects WHERE id=?", (p,)).fetchone():
            raise HTTPException(404)
        all_resources = rows(
            db, "SELECT * FROM resources WHERE project=? ORDER BY id", (p,)
        )
        facts = _rank_resources(
            all_resources, cleaned, limit=limit, kind=kind, authority=authority
        )
        for fact in facts:
            _hydrate_resource(db, p, fact)
    return {"project": p, "resources": facts}


@app.get("/projects/{p}/resources/{r}")
def resource_detail(p: Id, r: Id, actor=read):
    with database() as db:
        db.execute("BEGIN")
        if not db.execute("SELECT 1 FROM projects WHERE id=?", (p,)).fetchone():
            raise HTTPException(404)
        row = db.execute(
            "SELECT * FROM resources WHERE project=? AND id=?", (p, r)
        ).fetchone()
        if not row:
            raise HTTPException(404)
        fact = _hydrate_resource(
            db,
            p,
            dict(row),
            change_limit=10,
            link_limit=50,
            inference_limit=10,
            include_direction=True,
        )
    return JSONResponse(
        {"project": p, "resource": fact},
        headers={"Cache-Control": "private, no-store"},
    )


@app.post("/projects/{p}/jobs/{event}/retry")
def retry(p: Id, event: int, actor=founder):
    with database() as db:
        changed = db.execute(
            """UPDATE jobs SET status='queued',attempts=0,owner=NULL,expires=NULL
                             WHERE event=? AND status='failed'
                             AND event IN (SELECT id FROM events WHERE project=?)""",
            (event, p),
        ).rowcount
        if not changed:
            raise HTTPException(409, "Job is not failed")
        audit(db, p, actor, "job.requeue", event)
    return {"event": event}


@app.get("/projects/{p}/map")
def project_map(p: Id, actor=read):
    return JSONResponse(dashboard.snapshot(p), headers={"Cache-Control": "no-store"})


@app.post("/session")
def login(request: Request, remember: bool = False, actor=read):
    return sessions.create(request, remember)


@app.delete("/session")
def logout(request: Request, actor=read):
    return sessions.logout(request)


@app.get("/projects/{p}/stream")
async def project_stream(p: Id, request: Request, actor=read):
    cookie = request.cookies.get(sessions.COOKIE)
    if not cookie:
        raise HTTPException(403, "Dashboard session required")

    async def updates():
        previous = None
        idle = 0
        while True:
            with database() as db:
                identity = sessions.identity(db, cookie)
                if not identity or identity["scope"] not in ("*", p):
                    yield "event: expired\ndata: logout\n\n"
                    return
                current = db.execute(
                    "SELECT COALESCE(MAX(id),0) FROM audit WHERE project=?", (p,)
                ).fetchone()[0]
            if current != previous:
                yield f"data: {current}\n\n"
                previous = current
            elif idle % 15 == 0:
                yield ": heartbeat\n\n"
            idle += 1
            await asyncio.sleep(1)

    return StreamingResponse(
        updates(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )
