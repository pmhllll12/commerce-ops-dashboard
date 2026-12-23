import json
import threading
from contextlib import asynccontextmanager
from typing import Literal, Optional

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field, model_validator

from . import agent, auth, llm, policy_search, priority
from .db import connect, init_db, row_to_item
from .seed import seed_if_empty


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    seed_if_empty()
    # 정책 검색 모델(bge-m3·리랭커)을 백그라운드에서 미리 불러온다. 실패해도 서비스는 계속 뜬다.
    threading.Thread(target=policy_search.warmup, daemon=True).start()
    threading.Thread(target=llm.probe, daemon=True).start()
    yield


app = FastAPI(title="Commerce Ops API", lifespan=lifespan)
# 로그인 확인 → CORS 순서로 감싼다 (나중에 추가한 미들웨어가 바깥쪽). 401 응답에도 CORS 헤더가 붙게 CORS를 바깥에 둔다.
app.middleware("http")(auth.require_login)
app.add_middleware(CORSMiddleware, allow_origins=["http://localhost:5173"], allow_credentials=True,
                   allow_methods=["*"], allow_headers=["*"])
app.include_router(auth.router)


class ItemIn(BaseModel):
    kind: Literal["inquiry", "review"]
    customer: str = Field(min_length=1, max_length=50)
    text: str = Field(min_length=1, max_length=4000)
    auto_analyze: bool = True
    auto_answer: bool = False  # True면 분석 직후 처리안·답변 초안까지 생성 (발송은 하지 않음)

    @model_validator(mode="after")
    def _answer_needs_analysis(self):
        if self.auto_answer and not self.auto_analyze:
            raise ValueError("auto_answer는 auto_analyze가 true일 때만 쓸 수 있습니다.")
        return self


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
    result, analyzer = llm.analyze(row["text"], row["kind"], row["customer"])
    detail = priority.compute(result.scoring, result.category, result.extraction,
                              _get_order(conn, result.order_id))
    conn.execute(
        """UPDATE items SET analyzed=1, category=?, sentiment=?, urgency=?, priority_score=?,
           order_id=?, extracted=?, summary=?, analyzer=?, scoring=?, priority_level=?, priority_detail=?,
           answer=NULL WHERE id=?""",
        (result.category, result.sentiment, result.urgency, detail["total"], result.order_id,
         json.dumps({"product": result.product, "requested_action": result.requested_action,
                     "sentiment_detail": result.extraction.get("sentiment"),
                     "churn_signal": result.extraction.get("churn_signal"),
                     "missing_info": result.extraction.get("missing_info"),
                     "classification": result.classification, "extraction": result.extraction,
                     "scoring_facts": result.scoring_facts,
                     "steps": result.steps}, ensure_ascii=False),
         result.summary, analyzer,
         json.dumps(result.scoring, ensure_ascii=False), detail["level"],
         json.dumps(detail, ensure_ascii=False), item_id),
    )
    return _with_order(conn, item_id)


def _with_order(conn, item_id: int) -> dict:
    item = row_to_item(conn.execute("SELECT * FROM items WHERE id = ?", (item_id,)).fetchone())
    item["order"] = _get_order(conn, item["order_id"])
    return item


@app.get("/api/health")
def health():
    # llm: 설정된 분석기. llm_active: 지금 Claude가 실제로 응답하는지 (None이면 아직 확인 전)
    return {"ok": True, "llm": llm.MODEL if llm.api_key() else "rules (no API key)",
            "llm_active": llm.claude_active if llm.api_key() else False}


@app.post("/api/items", status_code=201)
def create_item(body: ItemIn):
    with connect() as conn:
        cur = conn.execute("INSERT INTO items (kind, customer, text) VALUES (?,?,?)",
                           (body.kind, body.customer, body.text))
        item_id = cur.lastrowid
        answer_error = None
        if body.auto_analyze:
            _analyze_item(conn, item_id)
            if body.auto_answer:
                # 등록·분석은 이미 끝났으므로 초안 생성이 실패해도 201로 응답하고 이유만 알린다.
                try:
                    _answer_item(conn, item_id)
                except HTTPException as exc:
                    answer_error = str(exc.detail)
                except Exception as exc:  # 규칙 기반 대체까지 실패한 경우
                    print(f"[api] auto_answer failed for item {item_id}: {type(exc).__name__}: {exc}")
                    answer_error = "답변 초안 생성에 실패했습니다. 상세 화면에서 다시 시도하세요."
        item = _with_order(conn, item_id)
        if body.auto_answer:
            item["answer_error"] = answer_error
        return item


@app.get("/api/items")
def list_items(
    kind: Optional[Literal["inquiry", "review"]] = None,
    category: Optional[str] = None,
    status: Optional[str] = None,
    priority_level: Optional[Literal["P1", "P2", "P3", "P4"]] = None,
    sort: Literal["priority", "recent"] = "priority",
):
    sql, args = "SELECT id FROM items WHERE 1=1", []
    for col, val in (("kind", kind), ("category", category), ("status", status),
                     ("priority_level", priority_level)):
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


def _analysis_from_item(item: dict) -> llm.Analysis:
    """저장된 분석 결과로 Analysis 를 다시 만든다 (처리안 단계 입력용)."""
    ex = item["extracted"] or {}
    extraction = ex.get("extraction") or {  # Phase 5 이전에 분석된 항목은 저장된 값으로 복원
        "order_id": item["order_id"] or "", "customer_name": item["customer"], "phone_last4": "",
        "product": ex.get("product") or "", "request": ex.get("requested_action") or "기타",
        "detail": item["summary"] or "", "sentiment": ex.get("sentiment_detail") or "중립",
        "churn_signal": bool(ex.get("churn_signal")), "missing_info": ex.get("missing_info") or []}
    return llm.Analysis(
        category=item["category"], sentiment=item["sentiment"], urgency=item["urgency"],
        order_id=item["order_id"], product=ex.get("product"), requested_action=ex.get("requested_action"),
        summary=item["summary"] or "", classification=ex.get("classification") or {},
        extraction=extraction, scoring=item["scoring"] or {})


def _answer_item(conn, item_id: int) -> dict:
    row = conn.execute("SELECT * FROM items WHERE id = ?", (item_id,)).fetchone()
    if not row:
        raise HTTPException(404, "item not found")
    item = row_to_item(row)
    if not item["analyzed"] or not item["scoring"]:
        raise HTTPException(409, "분석되지 않은 항목입니다. 먼저 분석을 실행하세요.")
    out = llm.answer(item["kind"], item["text"], item["customer"], _analysis_from_item(item))
    prev = item["answer"]
    if prev and out["analyzer"].startswith("rules") and not str(prev.get("analyzer")).startswith("rules"):
        # Claude를 쓸 수 없는 동안 다시 생성해도 이미 저장된 Claude 처리안을 규칙 기반 결과로 덮어쓰지 않는다
        return {**_with_order(conn, item_id), "answer_kept": True}
    conn.execute("UPDATE items SET answer=? WHERE id=?", (json.dumps(out, ensure_ascii=False), item_id))
    return _with_order(conn, item_id)


@app.post("/api/items/{item_id}/answer")
def answer_item(item_id: int):
    """주문 조회(function calling) + 처리안·고객 답변 초안 생성. 분석된 항목만 가능."""
    with connect() as conn:
        return _answer_item(conn, item_id)


class ChatMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=4000)


class ChatIn(BaseModel):
    messages: list[ChatMessage] = Field(min_length=1, max_length=40)
    item_id: Optional[int] = None  # 상담원이 지금 보고 있는 문의

    @model_validator(mode="after")
    def _ends_with_user(self):
        if self.messages[-1].role != "user":
            raise ValueError("마지막 메시지는 user 여야 합니다.")
        return self


@app.post("/api/agent/chat")
def agent_chat(body: ChatIn, request: Request):
    """Agent 채팅: 도구(주문·정책·문의 조회, 처리안 생성)를 써서 상담원 질문에 답한다. 고객에게 보내지는 않음."""
    def answer_fn(item_id: int) -> dict:
        with connect() as conn:
            return _answer_item(conn, item_id)

    return agent.chat([m.model_dump() for m in body.messages], body.item_id,
                      request.state.user["name"], answer_fn)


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
        urgent = conn.execute("SELECT COUNT(*) FROM items WHERE priority_level IN ('P1','P2') AND status != 'resolved'").fetchone()[0]
        by_cat = conn.execute("SELECT category, COUNT(*) c FROM items WHERE analyzed=1 GROUP BY category").fetchall()
        review = sum(row_to_item(r)["review_needed"] for r in
                     conn.execute("SELECT * FROM items WHERE analyzed=1 AND status != 'resolved'").fetchall())
        by_pri = conn.execute("SELECT priority_level, COUNT(*) c FROM items WHERE analyzed=1 GROUP BY priority_level").fetchall()
        by_sent = conn.execute("SELECT sentiment, COUNT(*) c FROM items WHERE analyzed=1 GROUP BY sentiment").fetchall()
    return {
        "total": total, "pending_analysis": pending, "urgent": urgent, "review_needed": review,
        "by_category": {r["category"]: r["c"] for r in by_cat},
        "by_priority": {r["priority_level"]: r["c"] for r in by_pri},
        "by_sentiment": {r["sentiment"]: r["c"] for r in by_sent},
    }
