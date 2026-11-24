"""우선순위 계산 (LLM이 아니라 코드가 한다: 재현 가능하고 근거를 추적할 수 있다).

우선순위 total = 루브릭 합계(money/time/emotion/risk 각 0~3, 합 0~12) + 주문 DB 사실 기반 가산점.
등급: total >= 8 → P1, >= 5 → P2, >= 2 → P3, 그 외 P4 (FDE와 동일).
"""
from datetime import date
from typing import Optional

DIMS = ("money", "time", "emotion", "risk")
PRE_SHIP_STATUSES = ("결제완료", "상품준비중")
# 배송중 주문의 경과일 기준: SHIPPING_DELAY_DAYS 이상이면 +1, 이후 2일마다 +1 (최대 +3)
SHIPPING_DELAY_DAYS = 3


def level_of(total: int) -> str:
    return "P1" if total >= 8 else "P2" if total >= 5 else "P3" if total >= 2 else "P4"


def _days_since(ordered_at: str, today: date) -> Optional[int]:
    try:
        return (today - date.fromisoformat(ordered_at[:10])).days
    except (ValueError, TypeError):
        return None


def bonuses(category: str, extraction: dict, order: Optional[dict], today: date) -> list[dict]:
    """주문 DB(orders)로 확인되는 사실만 가산점으로 센다. 연결된 주문이 없으면 가산점 없음."""
    if not order:
        return []
    out = []
    if extraction.get("request") == "주문취소" and order["status"] in PRE_SHIP_STATUSES:
        out.append({"points": 2, "reason": f"출고 전({order['status']}) 취소 요청 — 출고되면 취소 불가"})
    if category == "배송" and order["status"] == "배송중":
        days = _days_since(order["ordered_at"], today)
        if days is not None and days >= SHIPPING_DELAY_DAYS:
            pts = min(3, 1 + (days - SHIPPING_DELAY_DAYS) // 2)
            out.append({"points": pts, "reason": f"배송중인데 주문일로부터 {days}일 경과"})
    return out


def compute(scoring: dict, category: str, extraction: dict, order: Optional[dict], today: Optional[date] = None) -> dict:
    base = sum(scoring[k]["score"] for k in DIMS)
    bonus = bonuses(category, extraction, order, today or date.today())
    total = base + sum(b["points"] for b in bonus)
    return {"base": base, "bonus": bonus, "total": total, "level": level_of(total)}
