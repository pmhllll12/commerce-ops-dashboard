"""주문 DB 조회 (function calling 도구의 실제 구현).

LLM은 이 함수들을 직접 부르지 않는다. 모델이 tool_use 블록으로 요청하면
llm.answer()가 execute_tool()을 통해 대신 실행하고 결과를 tool_result로 돌려준다.
"""
import json
from datetime import date
from typing import Optional

from .db import connect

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


TOOLS = [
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


def execute_tool(name: str, args: dict) -> tuple[str, bool]:
    """(tool_result 문자열, is_error)"""
    if name == "get_order":
        v = order_view(str(args.get("order_id", "")))
        return (json.dumps(v, ensure_ascii=False), False) if v else (f"주문번호 {args.get('order_id')}를 찾을 수 없습니다.", True)
    if name == "find_orders_by_customer":
        hits = find_orders(str(args.get("customer_name", "")))
        return (json.dumps(hits, ensure_ascii=False), False) if hits else ("일치하는 고객 주문이 없습니다.", True)
    return f"알 수 없는 도구입니다: {name}", True
