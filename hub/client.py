import os
from urllib.parse import urlsplit

import httpx

from .models import Id
from pydantic import TypeAdapter


def checked_url(raw, local_only=False):
    parsed = urlsplit(raw)
    local = parsed.hostname in ("localhost", "127.0.0.1", "::1")
    if (
        not parsed.hostname
        or parsed.username is not None
        or parsed.query
        or parsed.fragment
        or parsed.scheme not in ("https", "http")
        or parsed.scheme == "http"
        and not local
        or local_only
        and not local
    ):
        raise ValueError("Expected HTTPS Hub URL or loopback HTTP URL")
    return raw.rstrip("/")


def _timeout() -> float:
    raw = os.getenv("HUB_TIMEOUT", "10")
    try:
        value = float(raw)
    except ValueError:
        return 10.0
    return max(1.0, min(60.0, value))


def hub_client():
    return httpx.Client(
        base_url=checked_url(os.getenv("HUB_URL", "http://127.0.0.1:8000")),
        headers={"Authorization": "Bearer " + os.environ["HUB_TOKEN"]},
        trust_env=False,
        timeout=_timeout(),
    )


def project_id(project: str | None = None) -> str:
    raw = os.environ["HUB_PROJECT"] if project is None else project
    return TypeAdapter(Id).validate_python(raw)


def project_path(project: str | None = None) -> str:
    return "/projects/" + project_id(project)
