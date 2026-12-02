import copy
import json
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path

from customer_service.config import Settings
from customer_service.sambungan import signatures
from customer_service.sambungan.schemas import parse_event
from customer_service.storage.database import Database

FIXTURES = Path(__file__).parent / "fixtures" / "synthetic"
SECRET = "test-secret"
PHONE = "628000000001"


def fixture(name):
    return json.loads((FIXTURES / name).read_text())


def iso(ts=None):
    return datetime.fromtimestamp(ts or time.time(), timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%S.000Z"
    )


def make_payload(name, event_id, message_id=None, **data):
    p = copy.deepcopy(fixture(name))
    p["event_id"] = event_id
    p["timestamp"] = data.pop("timestamp", iso())
    if message_id:
        p["data"]["message_id"] = message_id
    p["data"].update(data)
    return p


def headers(payload, raw, secret=SECRET):
    return {
        "x-sambungan-signature": signatures.sign(secret, raw),
        "x-sambungan-event": payload["event_type"],
        "x-sambungan-delivery": payload["event_id"],
        "x-sambungan-idempotency-key": f"{payload['data']['message_id']}_{payload['event_type']}_{payload['event_id'][-4:]}",
        "content-type": "application/json",
    }


def to_event(payload):
    return parse_event(
        payload["event_type"],
        payload["event_id"],
        f"{payload['data']['message_id']}_{payload['event_type']}_{payload['event_id']}",
        payload,
    )


class TempCase(unittest.TestCase):
    outbound_mode = "off"

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        root = Path(self._tmp.name)
        self.settings = Settings(
            data_dir=root,
            webhook_secret=SECRET,
            api_key="test-api-key-0123456",
            admin_token="admin-token-0123456789",
            ollama_model="m",
            outbound_mode=self.outbound_mode,
            allowlist=frozenset({PHONE}),
            max_body_bytes=4096,
        )
        self.db = Database(self.settings.db_path)
        self.db.initialize()

    def write_doc(
        self,
        name,
        status="approved",
        body="# Mengundang bot\nUntuk mengundang bot buka halaman https://vanillate.id/invite lalu pilih server.\n",
        verified="2026-12-01",
    ):
        d = self.settings.knowledge_dir
        d.mkdir(parents=True, exist_ok=True)
        (d / f"{name}.md").write_text(
            f"---\ntitle: Panduan {name}\nstatus: {status}\nlast_verified_at: {verified}\nsource: https://vanillate.id\nowner: founder\n---\n{body}"
        )
