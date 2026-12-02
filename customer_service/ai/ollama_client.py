from __future__ import annotations

import httpx

from .response_schema import JSON_SCHEMA


class OllamaUnavailable(Exception):
    """Ollama mati, model belum ada, atau timeout. Job ditunda, tidak dijawab asal."""


class OllamaClient:
    def __init__(
        self,
        base_url: str,
        model: str,
        timeout: float = 600.0,
        transport=None,
        keep_alive: str = "30m",
    ):
        self.model = model
        self.keep_alive = keep_alive
        self._http = httpx.AsyncClient(
            base_url=base_url.rstrip("/"), timeout=timeout, transport=transport
        )

    async def close(self) -> None:
        await self._http.aclose()

    async def available(self) -> bool:
        """True bila server menjawab dan model terpasang. Tidak pernah mengunduh model."""
        if not self.model:
            return False
        try:
            response = await self._http.get("/api/tags", timeout=5.0)
            response.raise_for_status()
            names = {m.get("name") for m in response.json().get("models", [])}
        except (httpx.HTTPError, ValueError):
            return False
        return self.model in names or f"{self.model}:latest" in names

    async def chat(self, messages: list[dict]) -> str:
        payload = {
            "model": self.model,
            "messages": messages,
            "stream": False,
            "keep_alive": self.keep_alive,
            "format": JSON_SCHEMA,
            "options": {"temperature": 0.2, "num_predict": 600},
        }
        try:
            response = await self._http.post("/api/chat", json=payload)
        except httpx.HTTPError as exc:
            raise OllamaUnavailable(type(exc).__name__) from exc
        if response.status_code >= 300:
            raise OllamaUnavailable(f"http {response.status_code}")
        try:
            return response.json()["message"]["content"]
        except (ValueError, KeyError, TypeError) as exc:
            raise OllamaUnavailable("respons tidak dikenali") from exc
