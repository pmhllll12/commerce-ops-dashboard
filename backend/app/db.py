import json
import os
import sqlite3
from pathlib import Path

DB_PATH = Path(os.getenv("COMMERCE_DB", Path(__file__).resolve().parent.parent / "commerce.db"))

SCHEMA = """
CREATE TABLE IF NOT EXISTS orders (
    order_id   TEXT PRIMARY KEY,
    customer   TEXT NOT NULL,
    product    TEXT NOT NULL,
    quantity   INTEGER NOT NULL DEFAULT 1,
    total      INTEGER NOT NULL,
    status     TEXT NOT NULL,
    tracking   TEXT,
    ordered_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS items (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    kind           TEXT NOT NULL CHECK (kind IN ('inquiry','review')),
    customer       TEXT NOT NULL,
    text           TEXT NOT NULL,
    created_at     TEXT NOT NULL DEFAULT (datetime('now')),
    analyzed       INTEGER NOT NULL DEFAULT 0,
    category       TEXT,
    sentiment      TEXT,
    urgency        INTEGER,
    priority_score INTEGER,
    order_id       TEXT,
    extracted      TEXT,
    summary        TEXT,
    analyzer       TEXT,
    status         TEXT NOT NULL DEFAULT 'open'
);
"""


def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    with connect() as conn:
        conn.executescript(SCHEMA)


def row_to_item(row: sqlite3.Row) -> dict:
    d = dict(row)
    d["extracted"] = json.loads(d["extracted"]) if d["extracted"] else None
    d["analyzed"] = bool(d["analyzed"])
    return d
