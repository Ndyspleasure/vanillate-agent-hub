from __future__ import annotations

import json
import re
from dataclasses import dataclass

JSON_SCHEMA = {
    "type": "object",
    "properties": {
        "answer": {"type": "string"},
        "source_ids": {"type": "array", "items": {"type": "string"}},
        "needs_human": {"type": "boolean"},
        "reason": {"type": "string"},
        "clarify": {"type": "boolean"},
    },
    "required": ["answer", "source_ids", "needs_human", "reason"],
    "additionalProperties": False,
}

_URL = re.compile(
    r"https?://[^\s)>\]]+|\b(?:[a-z0-9-]+\.)+(?:com|id|gg|io|net|org|app)(?:/\S*)?",
    re.I,
)
_MONEY = re.compile(
    r"(?:rp\.?\s?|idr\s?)\d[\d.,]*|\b\d[\d.,]*\s?(?:rb|ribu|jt|juta)\b", re.I
)
_SENSITIVE_ASK = re.compile(
    r"\b(kirim(?:kan)?|berikan|sebutkan|masukkan)\b.{0,40}\b(password|kata sandi|otp|token|api key|pin|cvv)\b",
    re.I,
)


class BadModelOutput(ValueError):
    pass


@dataclass(frozen=True)
class Answer:
    answer: str
    source_ids: list[str]
    needs_human: bool
    reason: str
    clarify: bool = False


def _norm(text: str) -> str:
    return re.sub(r"[\s.,]", "", text.lower())


def parse_and_validate(
    raw: str, allowed_ids: set[str], context_text: str, max_chars: int
) -> Answer:
    """Validasi struktur, sumber, dan grounding. Gagal = BadModelOutput (eskalasi, bukan jawaban)."""
    try:
        obj = json.loads(raw)
    except (TypeError, ValueError) as exc:
        raise BadModelOutput("bukan JSON") from exc
    required = set(JSON_SCHEMA["required"])
    if (
        not isinstance(obj, dict)
        or not required <= set(obj)
        or not set(obj) <= set(JSON_SCHEMA["properties"])
    ):
        raise BadModelOutput("kunci tidak sesuai")
    answer, ids, needs, reason = (
        obj["answer"],
        obj["source_ids"],
        obj["needs_human"],
        obj["reason"],
    )
    if not (
        isinstance(answer, str) and isinstance(reason, str) and isinstance(needs, bool)
    ):
        raise BadModelOutput("tipe salah")
    if not isinstance(ids, list) or not all(isinstance(i, str) for i in ids):
        raise BadModelOutput("source_ids salah")
    clarify = obj.get("clarify", False)
    if not isinstance(clarify, bool):
        raise BadModelOutput("tipe salah")
    if needs:
        return Answer("", [], True, reason[:200])
    answer = answer.strip()
    if clarify:
        # Pertanyaan balik: tidak butuh sumber, tetapi harus benar-benar pertanyaan singkat tanpa klaim apa pun.
        if not answer or len(answer) > 300 or "?" not in answer:
            raise BadModelOutput("klarifikasi tidak valid")
        if (
            _URL.search(answer)
            or _MONEY.search(answer)
            or _SENSITIVE_ASK.search(answer)
        ):
            raise BadModelOutput("klarifikasi memuat klaim")
        return Answer(answer, [], False, reason[:200], True)
    if not answer:
        raise BadModelOutput("jawaban kosong")
    if len(answer) > max_chars:
        raise BadModelOutput("jawaban terlalu panjang")
    if not ids or any(i not in allowed_ids for i in ids):
        raise BadModelOutput("source_ids tidak berasal dari retrieval")
    context = _norm(context_text)
    for pattern in (_URL, _MONEY):
        for found in pattern.findall(answer):
            if _norm(found) not in context:
                raise BadModelOutput("klaim tidak ada di sumber")
    if _SENSITIVE_ASK.search(answer):
        raise BadModelOutput("meminta data sensitif")
    return Answer(answer, ids, False, reason[:200])
