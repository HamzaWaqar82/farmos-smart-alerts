"""Data access layer (SQLite). The only module that runs SQL.

Tables mirror the Assignment 2 data design: the existing farmOS tables
(data_stream, basic_reading) and the new AI tables (anomaly_result,
model_version, review_feedback, scoring_event_log). There is deliberately no
method that updates or deletes a stored reading (business rule BR-7).
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    uid INTEGER PRIMARY KEY, name TEXT NOT NULL, role TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS data_stream (
    id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL, key_hash TEXT NOT NULL,
    min_valid REAL NOT NULL, max_valid REAL NOT NULL, unit TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS basic_reading (
    id INTEGER PRIMARY KEY AUTOINCREMENT, stream_id INTEGER NOT NULL REFERENCES data_stream(id),
    timestamp INTEGER NOT NULL, value REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_reading ON basic_reading(stream_id, timestamp);
CREATE TABLE IF NOT EXISTS model_version (
    id INTEGER PRIMARY KEY AUTOINCREMENT, stream_id INTEGER NOT NULL, version TEXT NOT NULL,
    algorithm TEXT NOT NULL, trained_from INTEGER, trained_to INTEGER, points INTEGER,
    status TEXT NOT NULL DEFAULT 'active', created INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS anomaly_result (
    id INTEGER PRIMARY KEY AUTOINCREMENT, reading_id INTEGER NOT NULL REFERENCES basic_reading(id),
    stream_id INTEGER NOT NULL, reading_timestamp INTEGER NOT NULL, value REAL NOT NULL,
    flag TEXT NOT NULL, score REAL, cutoff REAL, confidence REAL, reasons TEXT NOT NULL,
    model_version TEXT, source TEXT NOT NULL, status TEXT NOT NULL, shadow INTEGER NOT NULL,
    needs_review INTEGER NOT NULL, review_status TEXT NOT NULL, latency_ms REAL,
    request_id TEXT NOT NULL, created INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_result ON anomaly_result(stream_id, reading_timestamp);
CREATE TABLE IF NOT EXISTS review_feedback (
    id INTEGER PRIMARY KEY AUTOINCREMENT, anomaly_result_id INTEGER NOT NULL,
    uid INTEGER NOT NULL, action TEXT NOT NULL, corrected_flag TEXT, note TEXT,
    log_id INTEGER, created INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS scoring_event_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT, stream_id INTEGER, request_id TEXT, event TEXT NOT NULL,
    model_version TEXT, latency_ms REAL, message TEXT, created INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS observation_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT, stream_id INTEGER NOT NULL, name TEXT NOT NULL,
    notes TEXT, timestamp INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS outbox (
    id INTEGER PRIMARY KEY AUTOINCREMENT, notification_id TEXT NOT NULL, stream_id INTEGER,
    reading_id INTEGER, label TEXT NOT NULL, subject TEXT NOT NULL, body TEXT NOT NULL,
    created INTEGER NOT NULL
);
"""


def hash_key(key: str) -> str:
    """SHA-256 of a sensor key; only the hash is stored."""
    return hashlib.sha256(key.encode()).hexdigest()


@dataclass(frozen=True)
class StreamRow:
    """A row from data_stream."""

    id: int
    name: str
    key_hash: str
    min_valid: float
    max_valid: float
    unit: str


class Repository:
    """Thread-safe SQLite access for every table used by the workflow."""

    def __init__(self, path: str = ":memory:") -> None:
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.RLock()
        with self._tx() as cur:
            cur.executescript(SCHEMA)

    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Cursor]:
        with self._lock:
            cur = self._conn.cursor()
            try:
                yield cur
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise
            finally:
                cur.close()

    def _all(self, sql: str, args: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
        with self._tx() as cur:
            return [dict(r) for r in cur.execute(sql, args).fetchall()]

    # --- users and streams -------------------------------------------------
    def add_user(self, uid: int, name: str, role: str) -> None:
        with self._tx() as cur:
            cur.execute("INSERT OR REPLACE INTO users VALUES (?, ?, ?)", (uid, name, role))

    def user(self, uid: int) -> dict[str, Any] | None:
        rows = self._all("SELECT * FROM users WHERE uid = ?", (uid,))
        return rows[0] if rows else None

    def add_stream(
        self, name: str, private_key: str, min_valid: float, max_valid: float, unit: str = ""
    ) -> int:
        with self._tx() as cur:
            cur.execute(
                "INSERT INTO data_stream (name, key_hash, min_valid, max_valid, unit) "
                "VALUES (?, ?, ?, ?, ?)",
                (name, hash_key(private_key), min_valid, max_valid, unit),
            )
            return int(cur.lastrowid or 0)

    def stream(self, name: str) -> StreamRow | None:
        rows = self._all("SELECT * FROM data_stream WHERE name = ?", (name,))
        return StreamRow(**rows[0]) if rows else None

    def streams(self) -> list[StreamRow]:
        return [StreamRow(**r) for r in self._all("SELECT * FROM data_stream ORDER BY name")]

    # --- readings (insert and read only: BR-7) -----------------------------
    def insert_reading(self, stream_id: int, timestamp: int, value: float) -> int:
        with self._tx() as cur:
            cur.execute(
                "INSERT INTO basic_reading (stream_id, timestamp, value) VALUES (?, ?, ?)",
                (stream_id, timestamp, value),
            )
            return int(cur.lastrowid or 0)

    def insert_readings(self, stream_id: int, rows: list[tuple[int, float]]) -> None:
        with self._tx() as cur:
            cur.executemany(
                "INSERT INTO basic_reading (stream_id, timestamp, value) VALUES (?, ?, ?)",
                [(stream_id, t, v) for t, v in rows],
            )

    def history(self, stream_id: int, before: int, since: int) -> list[tuple[int, float]]:
        rows = self._all(
            "SELECT timestamp, value FROM basic_reading WHERE stream_id = ? "
            "AND timestamp < ? AND timestamp >= ? ORDER BY timestamp",
            (stream_id, before, since),
        )
        return [(int(r["timestamp"]), float(r["value"])) for r in rows]

    def readings(self, stream_id: int, limit: int = 100) -> list[dict[str, Any]]:
        return self._all(
            "SELECT * FROM basic_reading WHERE stream_id = ? ORDER BY timestamp DESC LIMIT ?",
            (stream_id, limit),
        )

    def all_readings_snapshot(self) -> list[tuple[Any, ...]]:
        return [
            tuple(r.values())
            for r in self._all("SELECT id, stream_id, timestamp, value FROM basic_reading")
        ]

    # --- AI results ----------------------------------------------------------
    def insert_result(self, row: dict[str, Any]) -> int:
        row = dict(row)
        row["reasons"] = json.dumps(list(row.get("reasons", ())))
        cols = ", ".join(row)
        marks = ", ".join("?" for _ in row)
        with self._tx() as cur:
            cur.execute(f"INSERT INTO anomaly_result ({cols}) VALUES ({marks})", tuple(row.values()))
            return int(cur.lastrowid or 0)

    def result(self, result_id: int) -> dict[str, Any] | None:
        rows = self._all("SELECT * FROM anomaly_result WHERE id = ?", (result_id,))
        if not rows:
            return None
        rows[0]["reasons"] = json.loads(rows[0]["reasons"])
        return rows[0]

    def results_for_stream(self, stream_id: int, limit: int = 100) -> list[dict[str, Any]]:
        rows = self._all(
            "SELECT * FROM anomaly_result WHERE stream_id = ? AND shadow = 0 "
            "ORDER BY reading_timestamp DESC, id DESC LIMIT ?",
            (stream_id, limit),
        )
        for r in rows:
            r["reasons"] = json.loads(r["reasons"])
        return rows

    def review_queue(self) -> list[dict[str, Any]]:
        rows = self._all(
            "SELECT * FROM anomaly_result WHERE needs_review = 1 AND review_status = 'pending' "
            "AND shadow = 0 ORDER BY confidence ASC, id ASC"
        )
        for r in rows:
            r["reasons"] = json.loads(r["reasons"])
        return rows

    def set_review_status(self, result_id: int, status: str) -> None:
        with self._tx() as cur:
            cur.execute(
                "UPDATE anomaly_result SET review_status = ? WHERE id = ?", (status, result_id)
            )

    # --- feedback, logs, outbox, models -------------------------------------
    def insert_feedback(self, row: dict[str, Any]) -> int:
        cols = ", ".join(row)
        marks = ", ".join("?" for _ in row)
        with self._tx() as cur:
            cur.execute(f"INSERT INTO review_feedback ({cols}) VALUES ({marks})", tuple(row.values()))
            return int(cur.lastrowid or 0)

    def feedback(self) -> list[dict[str, Any]]:
        return self._all("SELECT * FROM review_feedback ORDER BY id")

    def insert_observation(self, stream_id: int, name: str, notes: str, timestamp: int) -> int:
        with self._tx() as cur:
            cur.execute(
                "INSERT INTO observation_log (stream_id, name, notes, timestamp) VALUES (?,?,?,?)",
                (stream_id, name, notes, timestamp),
            )
            return int(cur.lastrowid or 0)

    def log_event(self, row: dict[str, Any]) -> None:
        cols = ", ".join(row)
        marks = ", ".join("?" for _ in row)
        with self._tx() as cur:
            cur.execute(f"INSERT INTO scoring_event_log ({cols}) VALUES ({marks})", tuple(row.values()))

    def events(self, limit: int = 200) -> list[dict[str, Any]]:
        return self._all("SELECT * FROM scoring_event_log ORDER BY id DESC LIMIT ?", (limit,))

    def add_outbox(self, row: dict[str, Any]) -> None:
        cols = ", ".join(row)
        marks = ", ".join("?" for _ in row)
        with self._tx() as cur:
            cur.execute(f"INSERT INTO outbox ({cols}) VALUES ({marks})", tuple(row.values()))

    def outbox(self) -> list[dict[str, Any]]:
        return self._all("SELECT * FROM outbox ORDER BY id")

    def add_model_version(self, row: dict[str, Any]) -> None:
        with self._tx() as cur:
            cur.execute(
                "UPDATE model_version SET status = 'retired' WHERE stream_id = ? "
                "AND algorithm = ? AND status = 'active'",
                (row["stream_id"], row["algorithm"]),
            )
            cols = ", ".join(row)
            marks = ", ".join("?" for _ in row)
            cur.execute(f"INSERT INTO model_version ({cols}) VALUES ({marks})", tuple(row.values()))

    def model_versions(self) -> list[dict[str, Any]]:
        return self._all("SELECT * FROM model_version ORDER BY id")
