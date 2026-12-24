"""Read-only MCP stdio client adapter for the authenticated Hub API."""

from collections import Counter
import json
import logging
import os
import time

import httpx
from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
from pydantic import TypeAdapter

from .client import hub_client, project_id, project_path
from .git_context import (
    catalog_map,
    catalog_resource,
    check,
    list_catalog_projects,
)
from .models import Authority, Id

logging.getLogger("httpx").setLevel(logging.WARNING)

INSTRUCTIONS = (
    "Vanillate Agent Hub is a read-only project context and architecture index. "
    "Use list_projects and get_project_map to orient yourself, get_project_context "
    "for multi-term ranked search, get_resource to inspect full relationships and "
    "evidence for one node, list_recent_jobs to review observed changes and Ollama "
    "proposals, get_hub_status to check local Hub availability, and check_git_drift "
    "to compare catalog commits against current Git main branches. "
    "Authority hierarchy: USER_DECISION and APPROVED_SPECIFICATION are authoritative; "
    "TECHNICAL_OBSERVATION and OLLAMA_OBSERVATION are derived and non-binding. "
    "When freshness is 'needs_review' or context_source is 'git_snapshot'/'local_catalog', "
    "verify the underlying repository files before relying on stale metadata."
)

READ_ONLY = ToolAnnotations(
    readOnlyHint=True,
    destructiveHint=False,
    idempotentHint=True,
    openWorldHint=False,
)
GIT_READ_ONLY = ToolAnnotations(
    readOnlyHint=True,
    destructiveHint=False,
    idempotentHint=True,
    openWorldHint=True,
)

server = FastMCP("Vanillate Agent Hub", instructions=INSTRUCTIONS)

_ID_ADAPTER = TypeAdapter(Id)
_AUTHORITY_ADAPTER = TypeAdapter(Authority)
_UNREACHABLE_STATUSES = (502, 503, 504)
_JOB_STATUSES = {"queued", "leased", "proposed", "accepted", "rejected", "failed"}


def _is_unreachable_http(exc: httpx.HTTPStatusError) -> bool:
    return exc.response.status_code in _UNREACHABLE_STATUSES


def _validate_id(value: str, label: str) -> str:
    try:
        return _ID_ADAPTER.validate_python(value)
    except Exception as exc:
        raise ValueError(f"Invalid {label}: {value!r}") from exc


def _resolve_project(project: str | None) -> str:
    if project is not None:
        return _validate_id(project, "project")
    raw = os.environ.get("HUB_PROJECT")
    if not raw:
        raise ValueError("Project is required when HUB_PROJECT is not set")
    return project_id(raw)


def _summarize_map(
    project: str,
    snapshot: dict,
    *,
    kind: str | None = None,
    changed_only: bool = False,
) -> dict:
    nodes = list(snapshot.get("nodes", []))
    links = list(snapshot.get("links", []))
    events = list(snapshot.get("events", []))
    total_nodes = len(nodes)
    if kind:
        nodes = [n for n in nodes if n.get("kind") == kind]
    if changed_only:
        nodes = [n for n in nodes if n.get("changed")]
    if kind or changed_only:
        node_ids = {n["id"] for n in nodes}
        links = [
            edge
            for edge in links
            if edge.get("origin") in node_ids or edge.get("target") in node_ids
        ]
    by_kind = dict(sorted(Counter(n.get("kind", "unknown") for n in nodes).items()))
    by_authority = dict(
        sorted(Counter(n.get("authority", "unknown") for n in nodes).items())
    )
    changed_count = sum(1 for n in nodes if n.get("changed"))
    result = {
        "project": project,
        "name": snapshot.get("name", project),
        "summary": {
            "total_nodes": total_nodes,
            "returned_nodes": len(nodes),
            "links": len(links),
            "changed_nodes": changed_count,
            "by_kind": by_kind,
            "by_authority": by_authority,
        },
        "nodes": nodes,
        "links": links,
        "events": events,
    }
    if "context_source" in snapshot:
        result["context_source"] = snapshot["context_source"]
    return result


@server.tool(annotations=READ_ONLY)
def get_project_context(
    query: str,
    project: str | None = None,
    limit: int = 5,
    kind: str | None = None,
    authority: str | None = None,
) -> dict:
    """Find source-backed context in a project using multi-term ranked search.

    Supports optional project override (defaults to HUB_PROJECT), result limit (1-25),
    and optional kind/authority filters. Automatically falls back to Git catalog
    comparison when the local Hub is unreachable.
    """
    cleaned = query.strip()
    if not 1 <= len(cleaned) <= 100:
        raise ValueError("Query must contain 1–100 non-whitespace characters")
    if not 1 <= limit <= 25:
        raise ValueError("Limit must be between 1 and 25")
    valid_kind = _validate_id(kind, "kind") if kind is not None else None
    valid_authority = (
        _AUTHORITY_ADAPTER.validate_python(authority) if authority is not None else None
    )
    target_project = _resolve_project(project)
    params: dict[str, str | int] = {"q": cleaned}
    if limit != 5:
        params["limit"] = limit
    if valid_kind is not None:
        params["kind"] = valid_kind
    if valid_authority is not None:
        params["authority"] = valid_authority
    try:
        with hub_client() as client:
            return (
                client.get(project_path(target_project) + "/context", params=params)
                .raise_for_status()
                .json()
            )
    except httpx.HTTPStatusError as exc:
        if not _is_unreachable_http(exc):
            raise
    except (httpx.ConnectError, httpx.TimeoutException):
        pass
    # Git uses only the client machine's independent repository credentials.
    if limit == 5 and valid_kind is None and valid_authority is None:
        report = check(target_project, cleaned)
    else:
        report = check(
            target_project,
            cleaned,
            limit=limit,
            kind=valid_kind,
            authority=valid_authority,
        )
    return {"hub_status": "unreachable", **report}


@server.tool(annotations=READ_ONLY)
def list_projects() -> list[dict]:
    """List projects visible to the configured identity (falls back to local catalog if Hub is offline)."""
    try:
        with hub_client() as client:
            return client.get("/projects").raise_for_status().json()
    except httpx.HTTPStatusError as exc:
        if not _is_unreachable_http(exc):
            raise
    except (httpx.ConnectError, httpx.TimeoutException):
        pass
    return [{"hub_status": "unreachable", **item} for item in list_catalog_projects()]


@server.tool(annotations=READ_ONLY)
def get_project_map(
    project: str | None = None,
    kind: str | None = None,
    changed_only: bool = False,
) -> dict:
    """Return the full resource graph (nodes, links, recent events, summary) for a project."""
    valid_kind = _validate_id(kind, "kind") if kind is not None else None
    target_project = _resolve_project(project)
    try:
        with hub_client() as client:
            snapshot = (
                client.get(project_path(target_project) + "/map")
                .raise_for_status()
                .json()
            )
        return _summarize_map(
            target_project, snapshot, kind=valid_kind, changed_only=changed_only
        )
    except httpx.HTTPStatusError as exc:
        if not _is_unreachable_http(exc):
            raise
    except (httpx.ConnectError, httpx.TimeoutException):
        pass
    snapshot = catalog_map(target_project, kind=valid_kind)
    return {
        "hub_status": "unreachable",
        **_summarize_map(
            target_project, snapshot, kind=valid_kind, changed_only=changed_only
        ),
    }


@server.tool(annotations=READ_ONLY)
def get_resource(resource_id: str, project: str | None = None) -> dict:
    """Inspect a single resource with all incoming/outgoing links, changes, and accepted inferences."""
    valid_resource = _validate_id(resource_id, "resource_id")
    target_project = _resolve_project(project)
    try:
        with hub_client() as client:
            response = client.get(
                f"{project_path(target_project)}/resources/{valid_resource}"
            )
            if response.status_code == 404:
                # Backward-compatible fallback for older Hub servers without /resources/{id}.
                fallback = client.get(
                    project_path(target_project) + "/context",
                    params={"q": valid_resource},
                )
                if fallback.status_code == 200:
                    payload = fallback.json()
                    for item in payload.get("resources", []):
                        if item.get("id") == valid_resource:
                            return {"project": target_project, "resource": item}
            response.raise_for_status()
            return response.json()
    except httpx.HTTPStatusError as exc:
        if not _is_unreachable_http(exc):
            raise
    except (httpx.ConnectError, httpx.TimeoutException):
        pass
    return {
        "hub_status": "unreachable",
        **catalog_resource(target_project, valid_resource),
    }


@server.tool(annotations=READ_ONLY)
def list_recent_jobs(
    project: str | None = None,
    status: str | None = None,
    limit: int = 20,
) -> dict:
    """List recent change events, indexing job statuses, and Ollama proposals for a project."""
    if not 1 <= limit <= 100:
        raise ValueError("Limit must be between 1 and 100")
    if status is not None and status not in _JOB_STATUSES:
        raise ValueError(f"Status must be one of: {', '.join(sorted(_JOB_STATUSES))}")
    target_project = _resolve_project(project)
    try:
        with hub_client() as client:
            all_jobs = (
                client.get(project_path(target_project) + "/jobs")
                .raise_for_status()
                .json()
            )
    except httpx.HTTPStatusError as exc:
        if not _is_unreachable_http(exc):
            raise
        return {
            "hub_status": "unreachable",
            "project": target_project,
            "total": 0,
            "returned": 0,
            "by_status": {},
            "jobs": [],
        }
    except (httpx.ConnectError, httpx.TimeoutException):
        return {
            "hub_status": "unreachable",
            "project": target_project,
            "total": 0,
            "returned": 0,
            "by_status": {},
            "jobs": [],
        }
    filtered = [
        job for job in all_jobs if status is None or job.get("status") == status
    ]
    counts = dict(
        sorted(Counter(job.get("status", "unknown") for job in all_jobs).items())
    )
    return {
        "project": target_project,
        "total": len(all_jobs),
        "returned": min(len(filtered), limit),
        "by_status": counts,
        "jobs": filtered[:limit],
    }


@server.tool(annotations=READ_ONLY)
def get_hub_status() -> dict:
    """Check whether the configured local Vanillate Agent Hub API is reachable and online."""
    configured_project = os.environ.get("HUB_PROJECT")
    started = time.perf_counter()
    try:
        with hub_client() as client:
            response = client.get("/api/computer-status")
        latency_ms = round((time.perf_counter() - started) * 1000, 1)
        if response.status_code == 200:
            body = response.json()
            return {
                "status": body.get("status", "online"),
                "service": body.get("service", "vanillate-local-hub"),
                "checked_at": body.get("checked_at"),
                "latency_ms": latency_ms,
                "configured_project": configured_project,
            }
        if response.status_code in (401, 403):
            return {
                "status": "auth_error",
                "http_status": response.status_code,
                "latency_ms": latency_ms,
                "configured_project": configured_project,
            }
        if response.status_code in _UNREACHABLE_STATUSES:
            return {
                "status": "offline",
                "http_status": response.status_code,
                "latency_ms": latency_ms,
                "configured_project": configured_project,
            }
        return {
            "status": "unknown",
            "http_status": response.status_code,
            "latency_ms": latency_ms,
            "configured_project": configured_project,
        }
    except (httpx.ConnectError, httpx.TimeoutException) as exc:
        latency_ms = round((time.perf_counter() - started) * 1000, 1)
        return {
            "status": "offline",
            "reason": type(exc).__name__,
            "latency_ms": latency_ms,
            "configured_project": configured_project,
        }


@server.tool(annotations=GIT_READ_ONLY)
def check_git_drift(project: str | None = None) -> dict:
    """Compare versioned Atlas catalog pinned commits against live GitHub main branches."""
    target = _validate_id(project, "project") if project is not None else None
    return check(target)


@server.resource(
    "vanillate://status",
    name="hub_status",
    description="Live availability status of the configured Vanillate Agent Hub.",
    mime_type="application/json",
)
def status_resource() -> str:
    return json.dumps(get_hub_status(), ensure_ascii=False, indent=2)


@server.resource(
    "vanillate://projects",
    name="projects_list",
    description="Projects visible to the configured Hub identity.",
    mime_type="application/json",
)
def projects_resource() -> str:
    return json.dumps(list_projects(), ensure_ascii=False, indent=2)


@server.resource(
    "vanillate://projects/{project}/map",
    name="project_map",
    description="Full resource graph (nodes, links, recent events) for a project.",
    mime_type="application/json",
)
def project_map_resource(project: str) -> str:
    return json.dumps(get_project_map(project=project), ensure_ascii=False, indent=2)


@server.resource(
    "vanillate://projects/{project}/jobs",
    name="project_jobs",
    description="Recent observed change events, indexing jobs, and proposals for a project.",
    mime_type="application/json",
)
def project_jobs_resource(project: str) -> str:
    return json.dumps(list_recent_jobs(project=project), ensure_ascii=False, indent=2)


@server.prompt(
    name="project_briefing",
    description="Generate an authoritative briefing for a Vanillate project before starting work.",
)
def project_briefing(project: str = "", focus: str = "") -> str:
    target = project.strip() or os.environ.get("HUB_PROJECT", "vanillate-bot")
    focus_note = f" focusing especially on '{focus.strip()}'" if focus.strip() else ""
    return (
        f"Prepare a concise technical briefing for project '{target}'{focus_note}.\n"
        f"1. Call get_project_map(project='{target}') to map components, documents, and recent changes.\n"
        f"2. Call list_recent_jobs(project='{target}') to check queued, proposed, or accepted observations.\n"
        f"3. Call check_git_drift(project='{target}') to see whether the catalog lags behind main.\n"
        f"4. Separate authoritative sources (USER_DECISION, APPROVED_SPECIFICATION) from derived "
        f"observations (TECHNICAL_OBSERVATION, OLLAMA_OBSERVATION) and flag any stale nodes needing verification."
    )


@server.prompt(
    name="impact_review",
    description="Trace linked components, evidence, and recent changes before modifying an area.",
)
def impact_review(area: str, project: str = "") -> str:
    target = project.strip() or os.environ.get("HUB_PROJECT", "vanillate-bot")
    return (
        f"Perform an impact review for '{area.strip()}' in project '{target}'.\n"
        f"1. Call get_project_context(query='{area.strip()}', project='{target}', limit=10).\n"
        f"2. For each key matching resource ID, call get_resource(resource_id=..., project='{target}') "
        f"to inspect incoming/outgoing links, evidence locators, and recent changes.\n"
        f"3. Summarize affected modules, upstream/downstream specs, and files that must be verified directly in Git."
    )


if __name__ == "__main__":
    server.run(transport="stdio")
