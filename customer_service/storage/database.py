from __future__ import annotations

import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

SCHEMA = Path(__file__).with_name("schema.sql")
SCHEMA_VERSION = 1


class Fts5Unavailable(RuntimeError):
    pass


def now() -> int:
    return int(time.time())


class Database:
    """SQLite lokal. Satu koneksi per operasi; transaksi eksplisit dengan BEGIN IMMEDIATE."""

    def __init__(self, path: Path):
        self.path = Path(path)

    def _open(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA synchronous=FULL")
        db.execute("PRAGMA busy_timeout=10000")
        return db

    @contextmanager
    def connect(self):
        db = self._open()
        try:
            yield db
        finally:
            db.close()

    @contextmanager
    def transaction(self):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                yield db
            except BaseException:
                db.execute("ROLLBACK")
                raise
            db.execute("COMMIT")

    def initialize(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            try:
                db.execute("CREATE VIRTUAL TABLE temp.fts5_probe USING fts5(x)")
                db.execute("DROP TABLE temp.fts5_probe")
            except sqlite3.OperationalError as exc:
                raise Fts5Unavailable(
                    "Build SQLite ini tidak mendukung FTS5. Pasang Python dengan SQLite berfitur FTS5."
                ) from exc
            db.execute("PRAGMA journal_mode=WAL")
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version == 0:
                db.executescript(
                    "BEGIN IMMEDIATE;\n"
                    + SCHEMA.read_text()
                    + f"\nPRAGMA user_version={SCHEMA_VERSION};\nCOMMIT;"
                )
            elif version != SCHEMA_VERSION:
                raise RuntimeError(f"Versi skema {version} tidak dikenal")

    def audit(
        self,
        db,
        actor: str,
        action: str,
        customer_id: str | None = None,
        detail: str | None = None,
    ):
        db.execute(
            "INSERT INTO audit_log(at, actor, action, customer_id, detail) VALUES (?,?,?,?,?)",
            (now(), actor, action, customer_id, detail),
        )

    def checkpoint_get(self, db, name: str, default: str | None = None) -> str | None:
        row = db.execute(
            "SELECT value FROM checkpoints WHERE name=?", (name,)
        ).fetchone()
        return row["value"] if row else default

    def checkpoint_set(self, db, name: str, value: str) -> None:
        db.execute(
            "INSERT INTO checkpoints(name,value,updated_at) VALUES (?,?,?) "
            "ON CONFLICT(name) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
            (name, value, now()),
        )

    def bump(self, db, name: str, by: int = 1) -> None:
        current = int(self.checkpoint_get(db, name, "0"))
        self.checkpoint_set(db, name, str(current + by))
