import json
from contextlib import asynccontextmanager
from typing import Literal, Optional

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from . import llm
from .db import connect, init_db, row_to_item
from .seed import seed_if_empty


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    seed_if_empty()
    yield


app = FastAPI(title="Commerce Ops API", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=["http://localhost:5173"], allow_methods=["*"], allow_headers=["*"])


class ItemIn(BaseModel):
    kind: Literal["inquiry", "review"]
    customer: str = Field(min_length=1, max_length=50)
    text: str = Field(min_length=1, max_length=4000)
    auto_analyze: bool = True


class StatusIn(BaseModel):
    status: Literal["open", "in_progress", "resolved"]


def _get_order(conn, order_id: Optional[str]) -> Optional[dict]:
    if not order_id:
        return None
    row = conn.execute("SELECT * FROM orders WHERE order_id = ?", (order_id,)).fetchone()
    return dict(row) if row else None


def _analyze_item(conn, item_id: int) -> dict:
    row = conn.execute("SELECT * FROM items WHERE id = ?", (item_id,)).fetchone()
    if not row:
        raise HTTPException(404, "item not found")
    result, analyzer = llm.analyze(row["text"], row["kind"])
    score = llm.priority_score(result, row["kind"])
    conn.execute(
        """UPDATE items SET analyzed=1, category=?, sentiment=?, urgency=?, priority_score=?,
           order_id=?, extracted=?, summary=?, analyzer=? WHERE id=?""",
        (result.category, result.sentiment, result.urgency, score, result.order_id,
         json.dumps({"product": result.product, "requested_action": result.requested_action}, ensure_ascii=False),
         result.summary, analyzer, item_id),
    )
    return _with_order(conn, item_id)


def _with_order(conn, item_id: int) -> dict:
    item = row_to_item(conn.execute("SELECT * FROM items WHERE id = ?", (item_id,)).fetchone())
    item["order"] = _get_order(conn, item["order_id"])
    return item


@app.get("/api/health")
def health():
    import os
    return {"ok": True, "llm": llm.MODEL if os.getenv("ANTHROPIC_API_KEY") else "rules (no API key)"}


@app.post("/api/items", status_code=201)
def create_item(body: ItemIn):
    with connect() as conn:
        cur = conn.execute("INSERT INTO items (kind, customer, text) VALUES (?,?,?)",
                           (body.kind, body.customer, body.text))
        item_id = cur.lastrowid
        if body.auto_analyze:
            return _analyze_item(conn, item_id)
        return _with_order(conn, item_id)


@app.get("/api/items")
def list_items(
    kind: Optional[Literal["inquiry", "review"]] = None,
    category: Optional[str] = None,
    status: Optional[str] = None,
    sort: Literal["priority", "recent"] = "priority",
):
    sql, args = "SELECT id FROM items WHERE 1=1", []
    for col, val in (("kind", kind), ("category", category), ("status", status)):
        if val:
            sql += f" AND {col} = ?"
            args.append(val)
    sql += " ORDER BY priority_score DESC, id DESC" if sort == "priority" else " ORDER BY id DESC"
    with connect() as conn:
        return [_with_order(conn, r["id"]) for r in conn.execute(sql, args).fetchall()]


@app.get("/api/items/{item_id}")
def get_item(item_id: int):
    with connect() as conn:
        if not conn.execute("SELECT 1 FROM items WHERE id=?", (item_id,)).fetchone():
            raise HTTPException(404, "item not found")
        return _with_order(conn, item_id)


@app.post("/api/items/{item_id}/analyze")
def analyze_item(item_id: int):
    with connect() as conn:
        return _analyze_item(conn, item_id)


@app.post("/api/analyze-pending")
def analyze_pending():
    with connect() as conn:
        ids = [r["id"] for r in conn.execute("SELECT id FROM items WHERE analyzed = 0").fetchall()]
        for i in ids:
            _analyze_item(conn, i)
    return {"analyzed": len(ids)}


@app.patch("/api/items/{item_id}/status")
def set_status(item_id: int, body: StatusIn):
    with connect() as conn:
        cur = conn.execute("UPDATE items SET status=? WHERE id=?", (body.status, item_id))
        if cur.rowcount == 0:
            raise HTTPException(404, "item not found")
        return _with_order(conn, item_id)


@app.get("/api/orders")
def list_orders(customer: Optional[str] = Query(None)):
    with connect() as conn:
        if customer:
            rows = conn.execute("SELECT * FROM orders WHERE customer = ? ORDER BY ordered_at DESC", (customer,))
        else:
            rows = conn.execute("SELECT * FROM orders ORDER BY ordered_at DESC")
        return [dict(r) for r in rows.fetchall()]


@app.get("/api/orders/{order_id}")
def get_order(order_id: str):
    with connect() as conn:
        order = _get_order(conn, order_id.upper())
        if not order:
            raise HTTPException(404, "order not found")
        return order


@app.get("/api/stats")
def stats():
    with connect() as conn:
        total = conn.execute("SELECT COUNT(*) FROM items").fetchone()[0]
        pending = conn.execute("SELECT COUNT(*) FROM items WHERE analyzed=0").fetchone()[0]
        urgent = conn.execute("SELECT COUNT(*) FROM items WHERE priority_score >= 70 AND status != 'resolved'").fetchone()[0]
        by_cat = conn.execute("SELECT category, COUNT(*) c FROM items WHERE analyzed=1 GROUP BY category").fetchall()
        by_sent = conn.execute("SELECT sentiment, COUNT(*) c FROM items WHERE analyzed=1 GROUP BY sentiment").fetchall()
    return {
        "total": total, "pending_analysis": pending, "urgent": urgent,
        "by_category": {r["category"]: r["c"] for r in by_cat},
        "by_sentiment": {r["sentiment"]: r["c"] for r in by_sent},
    }
