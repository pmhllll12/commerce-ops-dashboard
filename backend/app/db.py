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
    status         TEXT NOT NULL DEFAULT 'open',
    scoring        TEXT,
    priority_level TEXT,
    priority_detail TEXT,
    answer         TEXT
);
CREATE TABLE IF NOT EXISTS products (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT NOT NULL,
    price      INTEGER,
    category   TEXT,
    features   TEXT,
    materials  TEXT,
    sizes      TEXT,
    care       TEXT,
    target     TEXT,
    notes      TEXT,
    images     TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS contents (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    product_id INTEGER NOT NULL REFERENCES products(id),
    kind       TEXT NOT NULL CHECK (kind IN ('detail','cardnews')),
    tone       TEXT,
    data       TEXT NOT NULL,
    warnings   TEXT NOT NULL DEFAULT '[]',
    analyzer   TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);
"""


def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    with connect() as conn:
        conn.executescript(SCHEMA)
        # 기존 DB 마이그레이션: 새 컬럼 추가
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(items)")}
        for name in ("scoring", "priority_level", "priority_detail", "answer"):
            if name not in cols:
                conn.execute(f"ALTER TABLE items ADD COLUMN {name} TEXT")
        # 루브릭 채점 결과가 없는 이전 방식 분석 항목은 새 방식으로 다시 분석하도록 미분석 처리
        conn.execute("UPDATE items SET analyzed=0 WHERE analyzed=1 AND scoring IS NULL")


def row_to_item(row: sqlite3.Row) -> dict:
    d = dict(row)
    d["extracted"] = json.loads(d["extracted"]) if d["extracted"] else None
    for k in ("scoring", "priority_detail", "answer"):
        d[k] = json.loads(d[k]) if d.get(k) else None
    d["analyzed"] = bool(d["analyzed"])
    # 분류 확신도가 "높음"이 아니면 상담원 확인 대상 (평가: 높음 99.8%, 보통 89%, 낮음 0% 정확)
    conf = ((d["extracted"] or {}).get("classification") or {}).get("confidence")
    d["review_needed"] = d["analyzed"] and conf != "높음"
    return d
