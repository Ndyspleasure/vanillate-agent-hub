from __future__ import annotations

from dataclasses import dataclass
from typing import Iterator

import httpx


class SambunganError(Exception):
    pass


class Rejected(SambunganError):
    """Permintaan ditolak jelas oleh API (4xx selain 429). Tidak ada pesan terkirim."""

    def __init__(self, status: int, code: str):
        super().__init__(f"{status} {code}")
        self.status, self.code = status, code


class RateLimited(SambunganError):
    def __init__(self, retry_after: float):
        super().__init__("rate limited")
        self.retry_after = retry_after


class Ambiguous(SambunganError):
    """Hasil tidak pasti (timeout, 5xx, koneksi putus). Jangan kirim ulang tanpa rekonsiliasi."""


@dataclass(frozen=True)
class SendResult:
    message_id: str
    status: (
        str | None
    )  # apa adanya dari API; None bila field tidak ada (tidak ada nilai bawaan)


class SambunganClient:
    def __init__(
        self,
        base_url: str,
        api_key: str,
        phone_number_id: str = "",
        transport=None,
        timeout: float = 20.0,
    ):
        self._phone_number_id = phone_number_id
        self._http = httpx.Client(
            base_url=base_url.rstrip("/"),
            headers={
                "Authorization": f"Bearer {api_key}",
                "Accept": "application/json",
            },
            timeout=timeout,
            transport=transport,
        )

    def close(self) -> None:
        self._http.close()

    @staticmethod
    def _retry_after(response: httpx.Response) -> float:
        try:
            return max(
                1.0, min(float(response.headers.get("Retry-After", "30")), 3600.0)
            )
        except ValueError:
            return 30.0

    def send_text(self, customer_id: str, content: str) -> SendResult:
        body = {
            "customer_id": customer_id,
            "channel": "whatsapp",
            "message_type": "text",
            "content": content,
        }
        if self._phone_number_id:
            body["whatsapp_phone_number_id"] = self._phone_number_id
        try:
            response = self._http.post("/messages/send", json=body)
        except httpx.HTTPError as exc:
            raise Ambiguous(type(exc).__name__) from exc
        if response.status_code == 429:
            raise RateLimited(self._retry_after(response))
        if 400 <= response.status_code < 500:
            raise Rejected(response.status_code, self._code(response))
        if response.status_code >= 300:
            raise Ambiguous(f"http {response.status_code}")
        try:
            data = response.json()["data"]
            raw = data.get("status")  # JANGAN beri nilai bawaan "sent"
            return SendResult(
                str(data["message_id"]), raw if isinstance(raw, str) else None
            )
        except (ValueError, KeyError, TypeError) as exc:
            raise Ambiguous("respons tidak dikenali") from exc

    @staticmethod
    def _code(response: httpx.Response) -> str:
        try:
            body = response.json()
            err = body.get("error", body)
            return (
                str(err.get("code", "unknown")) if isinstance(err, dict) else "unknown"
            )
        except ValueError:
            return "unknown"

    def history(
        self,
        since: str | None = None,
        customer_id: str | None = None,
        limit: int = 200,
        max_pages: int = 25,
    ) -> Iterator[dict]:
        """Riwayat WhatsApp, terlama dahulu. Berhenti dengan galat bila API gagal."""
        cursor = None
        for _ in range(max_pages):
            params = {"channel": "whatsapp", "limit": limit}
            if since:
                params["since"] = since
            if customer_id:
                params["customer_id"] = customer_id
            if cursor:
                params["cursor"] = cursor
            try:
                response = self._http.get("/messages", params=params)
            except httpx.HTTPError as exc:
                raise SambunganError(type(exc).__name__) from exc
            if response.status_code == 429:
                raise RateLimited(self._retry_after(response))
            if response.status_code >= 300:
                raise SambunganError(f"history http {response.status_code}")
            body = response.json()
            yield from body.get("data", [])
            page = body.get("pagination", {})
            cursor = page.get("next_cursor")
            if not page.get("has_more") or not cursor:
                return
