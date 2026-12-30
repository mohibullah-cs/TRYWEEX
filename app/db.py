"""Small SQLite layer. One short-lived connection per operation (WAL mode)."""
import json
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from .config import settings

SCHEMA = """
CREATE TABLE IF NOT EXISTS workflows (
  id TEXT PRIMARY KEY, name TEXT NOT NULL, description TEXT NOT NULL DEFAULT '',
  definition TEXT NOT NULL, trigger_type TEXT NOT NULL, trigger_config TEXT NOT NULL,
  enabled INTEGER NOT NULL DEFAULT 1, webhook_secret TEXT NOT NULL,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS runs (
  id TEXT PRIMARY KEY, workflow_id TEXT NOT NULL, workflow_name TEXT NOT NULL,
  trigger TEXT NOT NULL, status TEXT NOT NULL, input TEXT NOT NULL, state TEXT NOT NULL,
  definition TEXT NOT NULL, current_node TEXT, error TEXT,
  started_at TEXT NOT NULL, finished_at TEXT);
CREATE INDEX IF NOT EXISTS runs_started ON runs(started_at DESC);
CREATE TABLE IF NOT EXISTS steps (
  id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
  node_id TEXT NOT NULL, node_type TEXT NOT NULL, name TEXT NOT NULL, status TEXT NOT NULL,
  attempts INTEGER NOT NULL, output TEXT, error TEXT, duration_ms INTEGER NOT NULL,
  created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS logs (
  id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
  level TEXT NOT NULL, message TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS approvals (
  id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
  node_id TEXT NOT NULL, action TEXT NOT NULL, status TEXT NOT NULL,
  note TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL, decided_at TEXT);
CREATE TABLE IF NOT EXISTS webhook_deliveries (
  signature TEXT PRIMARY KEY, workflow_id TEXT NOT NULL, received_at INTEGER NOT NULL);
"""

JSON_COLUMNS = {"definition", "trigger_config", "input", "state", "output", "action", "tools", "transcript", "calls", "args", "snapshot"}


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def new_id() -> str:
    return uuid.uuid4().hex[:16]


@contextmanager
def connect():
    conn = sqlite3.connect(settings.database_path, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def init_db() -> None:
    Path(settings.database_path).parent.mkdir(parents=True, exist_ok=True)
    with connect() as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        from .migrations import migrate
        migrate(conn)


def _decode(row: sqlite3.Row) -> dict:
    data = dict(row)
    for key in JSON_COLUMNS & data.keys():
        if data[key] is not None:
            data[key] = json.loads(data[key])
    return data


def _encode(values: dict) -> dict:
    return {
        k: json.dumps(v) if k in JSON_COLUMNS and v is not None else v
        for k, v in values.items()
    }


def query(sql: str, params: tuple = ()) -> list[dict]:
    with connect() as conn:
        return [_decode(r) for r in conn.execute(sql, params).fetchall()]


def one(sql: str, params: tuple = ()) -> dict | None:
    rows = query(sql, params)
    return rows[0] if rows else None


def execute(sql: str, params: tuple = ()) -> int:
    with connect() as conn:
        return conn.execute(sql, params).rowcount


# Table and column names below come only from application code, never from requests.
def insert(table: str, values: dict) -> None:
    data = _encode(values)
    marks = ",".join("?" * len(data))
    execute(f"INSERT INTO {table} ({','.join(data)}) VALUES ({marks})", tuple(data.values()))


def update(table: str, row_id: str, values: dict) -> None:
    data = _encode(values)
    sets = ",".join(f"{k}=?" for k in data)
    execute(f"UPDATE {table} SET {sets} WHERE id=?", (*data.values(), row_id))


def log(run_id: str, message: str, level: str = "info") -> None:
    insert("logs", {"run_id": run_id, "level": level, "message": message[:2000], "created_at": now()})
