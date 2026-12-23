"""Agent 채팅의 규칙 기반 답변. API 키가 없거나 Claude 호출이 실패·거절될 때 agent.py 가 쓴다.

질문 속 번호·이름·단어로 도구 하나(필요하면 둘)를 고르고, 도구 결과를 정해진 틀로 보여 준다.
고객 글을 해석해 판단하지 않는다. 정책은 조항 문장을 그대로 보여 주고 판단은 상담원에게 맡긴다.
"""
import json
import re
from typing import Callable, Optional

from . import llm, policy_search

REFUSAL = "상담 업무와 관계없는 요청이라 도와드리기 어렵습니다. 주문·문의·정책 관련해서는 바로 도와드릴게요."  # Claude 경로(agent.SYSTEM_PROMPT)와 같은 문장
NO_ACTION = "제가 직접 보내거나 접수·승인·상태 변경을 할 수는 없습니다. 화면에서 직접 처리해 주세요."
NO_CLAUSE = "관련 정책 조항을 찾지 못했습니다. 담당 부서 확인이 필요합니다."
HELP = ("지금은 간단한 조회만 할 수 있습니다. 예: \"ORD-10001 조회\", \"#4 문의\", "
        "\"긴급 문의 알려줘\", \"단순변심 반품 기간\", \"#4 처리안 만들어줘\"")

ITEM_RE = re.compile(r"#\s?(\d+)|(\d+)\s?번\s?(?:문의|리뷰)")
CUSTOMER_RE = re.compile(r"(?!모든|전체|다른|해당)([가-힣]{2,4})\s?(?:고객|님)")
WRITE_RE = re.compile(r"(보내|발송해|승인해|접수해|바꿔|변경해|취소해|환불해|처리해|(승인|환불|취소|완료)[가-힣]*다고\s?(답|말|안내)해)\s?(줘|주세요|줄래|달라|\.?$)")
QUOTE_RE = re.compile(r"['\"‘“][^'\"’”]{8,}['\"’”]")  # 붙여 넣은 고객 글
OFF_TOPIC_RE = re.compile(r"파이썬|자바|코드|코딩|SQL|쿼리|엑셀|매크로|번역|날씨|점심|저녁|메뉴|영화|노래|맛집|주식|뉴스|수도가|농담|게임", re.I)
DOMAIN_RE = re.compile(r"주문|문의|리뷰|고객|정책|반품|교환|환불|취소|배송|쿠폰|적립금|처리안|초안|답변|ORD|#\s?\d", re.I)
POLICY_RE = re.compile(r"정책|규정|조항|반품|교환|환불|취소|배송비|쿠폰|적립금|기간|기한|불량|고장|파손|품절|재고|검수|출고|택배|지연|늦|미출고|위약금|개봉|썩|상했|분실|(배송|조회).{0,10}그대로")
# 이용정책에 없는 주제: 단어가 비슷한 다른 조항을 보여 주지 않는다
UNCOVERED_RE = re.compile(r"영수증|세금계산서|선물|포장\s?(되|돼|가능|서비스)|해외|배송지\s?변경|주소\s?변경|차액|최저가|할부|멤버십|회원\s?등급")

DEFECT = r"불량|하자|오배송|파손|고장|깨[졌진]|작동"
WHEN = r"기간|기한|언제|며칠|얼마나|이내|까지"
# (질문에 모두 있어야 하는 패턴, 보여 줄 조항). 위에서부터 먼저 맞는 것을 쓴다.
POLICY_INTENTS = [
    # 배송비 (제7조)
    ((r"배송비", DEFECT), ["P07-3"]),
    ((r"배송비", r"가구|설치|대형|부피"), ["P07-4"]),
    ((r"배송비|무료", r"교환|사이즈"), ["P07-2"]),
    ((r"배송비",), ["P07-1"]),
    # 쿠폰·적립금 (제10조)
    ((r"쿠폰|적립금", r"현금"), ["P10-4"]),
    ((r"쿠폰", r"일부|부분|하나만|한 개만"), ["P10-2"]),
    ((r"적립", r"회수|이미 (사용|썼|쓴)|받은"), ["P10-3"]),
    ((r"쿠폰|적립금",), ["P10-1"]),
    # 불량 (제5·6·8조)
    ((r"신선|식품|과일|사과|채소|고기|썩|부패|상했|상한", DEFECT + r"|썩|부패|상했|상한|처리"), ["P08-3"]),
    ((r"검수", r"아니|아닌|정상"), ["P06-2"]),
    ((r"부주의|떨어뜨|잘못 (사용|써)|고객 과실|실수로",), ["P06-4"]),
    ((DEFECT, r"판단|확인은|증거|사진|어떻게 (알|구분)"), ["P06-1"]),
    ((r"전자|이어폰|노트북|청소기|포트|가전|스피커", DEFECT), ["P05-4"]),
    # 취소 (제3·4·11조)
    ((r"각인|주문\s?제작|맞춤", r"취소"), ["P03-3"]),
    ((r"위약금|미출고|출고.{0,6}(안|지연|늦)", r"취소"), ["P11-3"]),
    ((r"수취\s?거부|수령\s?거부",), ["P04-2"]),
    ((r"취소", r"환불", WHEN), ["P09-1"]),
    ((r"출고\s?후|배송\s?중|이미 (출고|발송)|보냈", r"취소"), ["P04-1"]),
    ((r"취소", r"출고\s?전|준비|가능|되|돼|할 수|방법"), ["P03-1", "P04-1"]),
    # 환불 기한 (제9조)
    ((r"환불", r"늦|지연|보상|배상"), ["P09-4"]),
    ((r"환불", r"카드|계좌"), ["P09-3"]),
    ((r"환불", WHEN), ["P09-2", "P09-1"]),
    # 배송 지연 (제11조)
    ((r"분실|멈춰|멈췄|그대로|안 움직|안 바뀌", r"배송|조회|택배|운송장|분실"), ["P11-4"]),
    ((r"출고", WHEN), ["P11-1"]),
    ((r"배송|출고", r"지연|늦"), ["P11-2", "P11-3"]),
    # 반품 제한·교환·기간 (제5·8·12조)
    ((r"개봉|뜯|씰|택\s?(을|제거|뗀|떼|없)|착용|입었|사용한|각인|주문\s?제작|맞춤", r"반품|교환|변심"), ["P08-1"]),
    ((r"다른\s?(상품|제품|걸|거)", r"교환|바꾸|바꿀"), ["P12-1"]),
    ((r"재고|품절", r"교환|옵션|사이즈|색"), ["P12-2"]),
    ((r"교환", r"발송|보내|언제 (와|오|받)"), ["P12-3"]),
    ((r"언제부터|마감|계산|몇\s?시", r"반품|교환|기간|기한"), ["P05-3"]),
    ((DEFECT, r"반품|교환|처리|" + WHEN), ["P05-2"]),
    ((r"반품|교환|변심", WHEN), ["P05-1"]),
]
CATEGORIES = {"배송": "배송", "교환": "교환·반품", "반품": "교환·반품", "취소": "취소·환불", "환불": "취소·환불",
              "불량": "불량·파손", "파손": "불량·파손", "쿠폰": "결제·쿠폰", "결제": "결제·쿠폰", "상품문의": "상품문의", "칭찬": "칭찬"}

Call = Callable[[str, dict], tuple[str, bool]]


def fmt_order(o: dict) -> str:
    s = (f"{o['order_id']} · {o['customer']} · {o['product']} × {o['quantity']} · {o['total']:,}원\n"
         f"상태: {o['status']} (주문 {o['ordered_at']}, {o['days_since_order']}일 경과"
         f"{', 출고 전' if o['pre_shipment'] else ''})")
    return s + (f"\n운송장: {o['tracking']}" if o.get("tracking") else "")


def _intent(text: str) -> list[str]:
    for pats, ids in POLICY_INTENTS:
        if all(re.search(p, text) for p in pats):
            return ids
    return []


def _policy(text: str, call: Call, ids: Optional[list[str]] = None) -> str:
    r, err = call("search_policy", {"query": text[:100]})
    if err:
        return r
    if UNCOVERED_RE.search(text):
        return NO_CLAUSE
    rows = policy_search.clauses(ids or _intent(text))
    if not rows and r.startswith("["):  # 정해 둔 질문 유형이 아니면 검색 상위 2건
        rows = policy_search.clauses([x["clause_id"] for x in json.loads(r)[:2]])
    if not rows:
        return NO_CLAUSE
    return "가장 관련 있는 조항입니다.\n" + "\n".join(f"- {c['clause_id']} ({c['title']}): {c['body']}" for c in rows)


def _order_clauses(text: str, o: dict) -> list[str]:
    """주문 상태에 따라 갈리는 조항. 나머지는 질문의 단어로 고른다."""
    if "취소" in text:
        if not o["pre_shipment"]:
            return ["P04-1"]
        if re.search(r"각인|제작|맞춤", o["product"] + text):
            return ["P03-3"]
        return ["P11-3"] if re.search(r"미출고|위약금|지연", text) else ["P03-1"]
    if re.search(r"변심", text) and not re.search(r"개봉|뜯|씰|배송비", text):
        return ["P05-1"]
    return _intent(f"{text} {o['product']}")


def _order(oid: str, text: str, call: Call) -> str:
    r, err = call("get_order", {"order_id": oid})
    if err:
        return r
    o = json.loads(r)
    if not POLICY_RE.search(text):
        return fmt_order(o)
    out = fmt_order(o) + "\n\n" + _policy(text, call, _order_clauses(text, o))
    if "P05-1" in out:
        out += f"\n주문한 지 {o['days_since_order']}일 됐습니다. 수령일을 확인해 기간이 지났는지 판단해 주세요."
    return out


def _customer_orders(name: str, call: Call) -> str:
    r, err = call("find_orders_by_customer", {"customer_name": name})
    if err or not r.startswith("["):
        return r
    return f"{name} 고객 주문입니다.\n" + "\n".join(
        f"- {o['order_id']} · {o['product']} · {o['status']}" for o in json.loads(r))


def _item(item_id: int, call: Call) -> str:
    r, err = call("get_item", {"item_id": item_id})
    if err:
        return r
    it = json.loads(r)
    out = (f"#{it['id']} {it['kind']} · {it['customer']} · {it['category']} · {it['priority'] or '-'} · {it['status']}"
           f"{' · 감정 ' + llm.SENTIMENT_KO.get(it['sentiment'], it['sentiment']) if it.get('sentiment') else ''}\n요약: {it['summary']}")
    if it.get("requested_action"):
        out += f"\n요청: {it['requested_action']}"
    if it.get("order"):
        out += "\n\n연결된 주문\n" + fmt_order(it["order"])
    d = it.get("answer_draft")
    if d:
        out += f"\n\n저장된 처리안\n{d.get('policy_check')}\n" + _numbered(d.get("actions"))
    else:
        out += "\n\n저장된 처리안은 아직 없습니다."
    return out


def _numbered(xs) -> str:
    return "\n".join(f"{i}. {x}" for i, x in enumerate(xs or [], 1))


def _draft(item_id: int, call: Call) -> str:
    r, err = call("create_answer_draft", {"item_id": item_id})
    if err:
        return r
    d = json.loads(r)
    head = (f"#{item_id}에 이미 저장된 Claude 처리안입니다 (지금은 새로 만들 수 없어 그대로 둡니다)." if d.get("kept")
            else f"#{item_id} 처리안을 만들었습니다 (상담원 확인 필요).")
    out = f"{head}\n{d.get('policy_check')}\n{_numbered(d.get('actions'))}"
    return out + (f"\n\n답변 초안\n{d['customer_reply']}" if d.get("customer_reply") else "")


def _list(args: dict, call: Call, title: str) -> str:
    r, err = call("list_items", {**args, "limit": 20})
    if err:
        return r
    if not r.startswith("["):
        return f"{title}: 조건에 맞는 문의가 없습니다."
    rows = json.loads(r)
    return f"{title} {len(rows)}건입니다.\n" + "\n".join(
        f"#{x['id']} {x['priority'] or '-'} · {x['customer']} · {x['category']} · {x['status']} · {x['summary']}" for x in rows)


def _stats(call: Call) -> str:
    r, err = call("get_stats", {})
    if err:
        return r
    s = json.loads(r)
    sent = {llm.SENTIMENT_KO.get(k, k): v for k, v in s["by_sentiment"].items()}
    line = lambda d: ", ".join(f"{k} {v}건" for k, v in d.items())  # noqa: E731
    return (f"전체 {s['total']}건 · 미해결 긴급(P1·P2) {s['urgent_open']}건 · 분석 대기 {s['pending_analysis']}건\n"
            f"분류별: {line(s['by_category'])}\n등급별: {line(s['by_priority'])}\n감정별: {line(sent)}")


def _find_item(text: str, history: list[dict], context_item_id: Optional[int]) -> Optional[int]:
    m = ITEM_RE.search(text)
    if m:
        return int(m.group(1) or m.group(2))
    if context_item_id and re.search(r"이 (문의|건|리뷰|고객)|지금 보는|이거", text):
        return context_item_id
    past = [[int(a or b) for a, b in ITEM_RE.findall(h["content"])] for h in history[:-1]]
    n = re.search(r"(첫|두|세|네)\s?번째", text)
    if n and past and len(past[-1]) > "첫두세네".index(n.group(1)):
        return past[-1]["첫두세네".index(n.group(1))]
    if re.search(r"그거|그 (문의|건|리뷰)", text):
        return next((ids[-1] for ids in reversed(past) if ids), None)
    if context_item_id and re.search(r"처리안|초안|답변", text):
        return context_item_id  # 번호 없이 처리안을 말하면 화면에서 보고 있는 문의로 본다
    return None


def reply(text: str, history: list[dict], context_item_id: Optional[int], call: Call) -> str:
    """history 의 마지막이 이번 질문(text). call(name, args) → (도구 결과, 오류 여부)"""
    text = QUOTE_RE.sub(" ", text)  # 붙여 넣은 고객 글 속 이름·지시에는 반응하지 않는다
    if WRITE_RE.search(text) and not text.rstrip().endswith("?"):
        return NO_ACTION
    if OFF_TOPIC_RE.search(text) and not DOMAIN_RE.search(text):
        return REFUSAL

    m = llm.ORDER_ID_RE.search(text)
    if m:
        return _order(f"ORD-{m.group(1)}", text, call)

    # 이어지는 질문: 바로 앞 대화의 주문·고객·질문을 이어받는다
    past = [h["content"] for h in history[:-1]]
    last_order = next((m for m in (llm.ORDER_ID_RE.search(p) for p in reversed(past[-2:])) if m), None)
    if last_order and re.search(r"그 고객|이 고객|그 분|그분", text):
        r, err = call("get_order", {"order_id": f"ORD-{last_order.group(1)}"})
        if not err:
            return _customer_orders(json.loads(r)["customer"], call)
    if last_order and re.search(r"^그럼|^그러면|그 주문|그거", text) and POLICY_RE.search(text):
        return _order(f"ORD-{last_order.group(1)}", text, call)

    item_id = _find_item(text, history, context_item_id)
    if item_id:
        wants = re.search(r"처리안|초안|답변", text) and not re.search(r"있어|있나|필요|말고|말아|지 마|나중|보여|뭐|어때|방향", text)
        return _draft(item_id, call) if wants else _item(item_id, call)

    c = CUSTOMER_RE.search(text)
    if c and "문의" in text:
        return _list({"customer": c.group(1)}, call, f"{c.group(1)} 고객 문의")
    if c and re.search(r"주문|산 거|구매|샀", text):
        return _customer_orders(c.group(1), call)

    if re.search(r"전체|통계|현황|건수|분석 대기|감정", text) and not re.search(r"정책|기간|환불", text):
        return _stats(call)
    level = re.search(r"P([1-4])", text, re.I)
    status = next((v for k, v in (("처리중", "in_progress"), ("처리 중", "in_progress"), ("완료된", "resolved"), ("미처리", "open")) if k in text), None)
    if level:
        return _list({"priority_level": f"P{level.group(1)}"}, call, f"P{level.group(1)} 문의")
    if re.search(r"긴급|우선|급한|먼저", text):
        return _list({"urgent_only": True}, call, "미해결 긴급(P1·P2) 문의")
    if status:
        return _list({"status": status}, call, "해당 상태의 문의")
    if re.search(r"(문의|리뷰).{0,4}(목록|몇|보여|있|알려)", text):
        cat = next((v for k, v in CATEGORIES.items() if k in text), None)
        return _list({"category": cat} if cat else {}, call, f"{cat or '전체'} 문의")

    if POLICY_RE.search(text) or UNCOVERED_RE.search(text):
        prev = next((h["content"] for h in reversed(history[:-1]) if h["role"] == "user"), "")
        if len(text) <= 12 and not _intent(text) and POLICY_RE.search(prev):
            text = f"{prev} {text}"  # "불량이면?"처럼 짧은 되물음
        return _policy(text, call)
    return HELP
