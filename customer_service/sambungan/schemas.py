from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

EVENT_TYPES = {
    "message.received",
    "message.sent",
    "message.delivered",
    "message.read",
    "message.failed",
}


class InvalidEvent(ValueError):
    pass


@dataclass(frozen=True)
class Event:
    event_type: str
    event_id: str
    ts: int
    message_id: str
    customer_id: str
    phone: str | None
    channel: str
    direction: str
    message_type: str
    content: str | None
    has_media: bool
    sender_type: (
        str | None
    )  # tidak didokumentasikan di payload webhook; hanya dipakai bila ada
    idempotency_key: str | None
    # Perbandingan header X-Sambungan-Delivery dengan event_id: match, differs, atau absent.
    delivery_header: str = "match"


def parse_ts(value) -> int:
    if not isinstance(value, str):
        raise InvalidEvent("timestamp")
    try:
        return int(
            datetime.fromisoformat(value.replace("Z", "+00:00"))
            .astimezone(timezone.utc)
            .timestamp()
        )
    except ValueError as exc:
        raise InvalidEvent("timestamp") from exc


def _text(data: dict, key: str, required: bool = False) -> str | None:
    value = data.get(key)
    if value is None:
        if required:
            raise InvalidEvent(key)
        return None
    if not isinstance(value, str) or len(value) > 8192:
        raise InvalidEvent(key)
    return value


def parse_event(
    event_header: str, delivery_header: str, idempotency_key: str | None, payload
) -> Event:
    if not isinstance(payload, dict) or not isinstance(payload.get("data"), dict):
        raise InvalidEvent("struktur")
    event_type = payload.get("event_type")
    event_id = payload.get("event_id")
    if event_type not in EVENT_TYPES:
        raise InvalidEvent("event_type")
    if event_header != event_type:
        raise InvalidEvent("header event tidak cocok")
    if not isinstance(event_id, str) or not event_id:
        raise InvalidEvent("event_id")
    # Header delivery bukan bukti keaslian (tanda tangan HMAC yang menjaga itu). event_id di isi payload
    # adalah kunci dedup, jadi header yang hilang atau berbeda dicatat, tidak lagi menolak event.
    if not delivery_header:
        delivery_status = "absent"
    elif delivery_header == event_id:
        delivery_status = "match"
    else:
        delivery_status = "differs"
    data = payload["data"]
    message_id = _text(data, "message_id", True)
    customer_id = _text(data, "customer_id", True)
    media_url = _text(data, "media_url")
    message_type = (_text(data, "message_type") or "text").lower()
    content = _text(data, "content")
    return Event(
        event_type=event_type,
        event_id=event_id,
        ts=parse_ts(payload.get("timestamp")),
        message_id=message_id,
        customer_id=customer_id,
        phone=_text(data, "customer_phone"),
        channel=(_text(data, "channel") or "").lower(),
        direction=(_text(data, "direction") or "").lower(),
        message_type=message_type,
        content=content,
        has_media=bool(media_url) or message_type != "text",
        sender_type=(_text(data, "sender_type") or None),
        idempotency_key=idempotency_key,
        delivery_header=delivery_status,
    )
