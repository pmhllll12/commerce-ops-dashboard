"""주문 DB 조회 (function calling 도구의 실제 구현).

LLM은 이 함수들을 직접 부르지 않는다. 모델이 tool_use 블록으로 요청하면
llm.answer()가 execute_tool()을 통해 대신 실행하고 결과를 tool_result로 돌려준다.
"""
import json
from datetime import date
from typing import Optional

from .db import connect
from .prompts import CATEGORIES

PRE_SHIP_STATUSES = ("결제완료", "상품준비중")


def order_view(order_id: str, today: Optional[date] = None) -> Optional[dict]:
    """주문 1건 + 상담에 필요한 계산값(오늘 날짜, 주문 후 경과일, 출고 전 여부)."""
    today = today or date.today()
    with connect() as conn:
        row = conn.execute("SELECT * FROM orders WHERE order_id = ?", (order_id.strip().upper(),)).fetchone()
    if not row:
        return None
    o = dict(row)
    try:
        days = (today - date.fromisoformat(o["ordered_at"][:10])).days
    except ValueError:
        days = None
    return {**o, "today": today.isoformat(), "days_since_order": days,
            "pre_shipment": o["status"] in PRE_SHIP_STATUSES}


def find_orders(customer_name: str) -> list[dict]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT order_id, ordered_at, status, product FROM orders WHERE customer = ? ORDER BY ordered_at DESC",
            (customer_name.strip(),)).fetchall()
    return [dict(r) for r in rows]


SEARCH_POLICY_TOOL = {
    "name": "search_policy",
    "description": (
        "커머스 이용정책에서 조항을 검색합니다. 취소·반품·교환·환불·불량·배송 지연·쿠폰·적립금처럼 "
        "기간이나 조건 판단이 필요할 때 주문 조회 뒤에 호출합니다. 고객 문장을 그대로 넣지 말고 "
        "'단순변심 반품 기간', '불량 반품 배송비'처럼 판단할 쟁점을 짧은 질의로 씁니다. 쟁점이 여럿이면 쟁점마다 따로 호출합니다. "
        "관련 조항을 최대 3건 {clause_id, title, text, score}로 돌려주며, 관련 조항이 없으면 '관련 조항 없음'을 돌려줍니다."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "query": {"type": "string", "description": "검색 질의. 예: 단순변심 반품 기간"},
            "category": {"type": "string", "enum": CATEGORIES, "description": "앞 단계 분류값 (선택)"},
        },
        "required": ["query"],
    },
}

ORDER_TOOLS = [
    {
        "name": "get_order",
        "description": (
            "주문번호로 주문 1건을 조회합니다. 고객 이름, 상품, 수량, 금액, 주문 상태, 운송장, 주문일, "
            "오늘 날짜, 주문 후 경과일(days_since_order), 출고 전 여부(pre_shipment)를 돌려줍니다. "
            "문의에 주문번호가 있으면 가장 먼저 호출합니다."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"order_id": {"type": "string", "description": "주문번호. 예: ORD-10001"}},
            "required": ["order_id"],
        },
    },
    {
        "name": "find_orders_by_customer",
        "description": (
            "주문번호가 없을 때 고객 이름으로 최근 주문 목록을 찾습니다. "
            "주문번호·주문일·상태·상품명만 돌려주므로, 대상 주문을 특정한 뒤 get_order로 상세를 조회합니다."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"customer_name": {"type": "string", "description": "고객 이름"}},
            "required": ["customer_name"],
        },
    },
]
TOOLS = ORDER_TOOLS + [SEARCH_POLICY_TOOL]


def search_policy(query: str, category: Optional[str] = None) -> dict:
    """정책 검색 도구의 실제 구현 (무거운 모델은 첫 호출 때 불러온다)."""
    from .policy_search import search_policy as _search
    return _search(query, category)


def execute_tool(name: str, args: dict) -> tuple[str, bool]:
    """(tool_result 문자열, is_error)"""
    if name == "get_order":
        v = order_view(str(args.get("order_id", "")))
        return (json.dumps(v, ensure_ascii=False), False) if v else (f"주문번호 {args.get('order_id')}를 찾을 수 없습니다.", True)
    if name == "find_orders_by_customer":
        hits = find_orders(str(args.get("customer_name", "")))
        return (json.dumps(hits, ensure_ascii=False), False) if hits else ("일치하는 고객 주문이 없습니다.", True)
    if name == "search_policy":
        query = str(args.get("query", "")).strip()
        if not query:
            return "검색 질의(query)가 비어 있습니다.", True
        try:
            r = search_policy(query, args.get("category") or None)
        except Exception as e:  # 색인·의존성 문제로 검색 자체가 안 될 때
            return f"정책 검색을 사용할 수 없습니다: {type(e).__name__}", True
        if not r["results"]:
            return r["message"], False  # 관련 조항 없음은 오류가 아니다
        return json.dumps(r["results"], ensure_ascii=False), False
    return f"알 수 없는 도구입니다: {name}", True
