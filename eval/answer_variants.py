"""처리안 변형 (Phase 3 비교). 서비스 코드(llm._answer_claude)를 그대로 쓰고 프롬프트·스키마·도구만 바꾼다.

A0 도구 없음   : 처리안 v1 프롬프트(정책 DB 없음) + 주문 도구만
A1 검색 도구   : 처리안 v2 + 주문 도구 + search_policy
A3 수령일 규칙 : A1 + 수령 시점 규칙(고객이 말한 수령 시점으로 판정, 말하지 않았으면 확인 필요)
A4 수령일 규칙 : A2 + 같은 규칙
A5 검수 규칙   : A3 + 검수는 처리 절차일 뿐 보류 사유가 아님(라벨 관례 3·6)
A6 근거 규칙   : A5 + 검색한 조항 밖의 절차·조건을 덧붙이지 않음(A5에서 늘어난 근거 없는 단정 줄이기)
A7 범위 조정   : A6 + 수령일 보류는 단순변심 7일 판정에만, 판단에 쓴 조항은 빠짐없이 인용
A8 안내 규칙   : A7 + 정책 내용만 묻는 문의는 반품 가능 여부를 따지지 않음, 불량은 "접수 가능"까지만
A9 제한 규칙   : A8 + 가능 판정 전에 반품 제한·고객 과실·상품군 조항 확인 (= 서비스 처리안 v3, 2026-12-22)
A2 사전 주입   : 정책 관련 분류면 코드가 고객 글로 미리 검색해 <policy> 블록으로 넣음 + 주문 도구만

세 변형 모두 같은 판정 필드(policy_decision, 평가용)를 스키마와 프롬프트 끝에 붙인다.
"""
import copy

from app import llm, policy_search, shop
from app.prompts import ANSWER_PROMPT, ANSWER_PROMPT_V1, ANSWER_PROMPT_V2, ANSWER_SCHEMA, ANSWER_SCHEMA_V1

DECISIONS = ["가능", "불가", "확인 필요", "안내", "조항 없음", "해당 없음"]

DECISION_ADDENDUM = """

## 판정 (policy_decision)
처리안 제출 시 정책 판정을 아래 6개 중 하나로 고릅니다.
- 가능: 정책상 요청대로 처리할 수 있다 (배송비 공제·위약금 같은 조건이 붙어도 가능)
- 불가: 정책상 요청대로는 안 된다 (다른 경로를 안내하는 경우 포함)
- 확인 필요: 판정에 필요한 사실(수령일, 검수 결과 등)이 없어 지금 확정할 수 없다
- 안내: 판정할 요청 없이 정책 내용(배송비, 환불 시점 등)을 묻는다
- 조항 없음: 정책 판단이 필요한 요구인데 근거로 쓸 조항이 없다
- 해당 없음: 정책 판단이 필요 없다 (칭찬, 상품 사양 문의, 단순 조회)"""


def with_decision(schema: dict) -> dict:
    s = copy.deepcopy(schema)
    s["properties"]["policy_decision"] = {"type": "string", "enum": DECISIONS}
    s["required"] = [*s["required"], "policy_decision"]
    return s


_RECEIPT_OLD = ('"수령 후 7일 이내"처럼 수령일이 필요한 기간 판정은 조항을 인용한 뒤 "수령일 확인 필요"로 남깁니다. ')
_RECEIPT_NEW = """수령일이 필요한 기간 판정은 아래 순서로 합니다.
  1. 고객 글에 수령 시점이 있으면("어제 받았어요", "받은 지 열흘") 그 말을 기준으로 가능/불가를 판정합니다. DB에 수령일이 없다는 이유로 보류하지 않습니다. policy_check에 "고객이 말한 수령 시점 기준"이라고 쓰고, 실제 배송완료일 대조는 actions에 넣습니다.
  2. 고객 글에 수령 시점이 없고 그에 따라 결과가 달라지면 "수령일 확인 필요"로 남깁니다. 주문일로 수령일을 추측하지 않습니다.
  3. 고객이 말한 수령 시점이 주문일보다 앞서는 등 주문 사실과 맞지 않으면 확인 필요로 남깁니다.
- """


def with_receipt_rule(p: str) -> str:
    assert _RECEIPT_OLD in p, "수령일 규칙 치환 실패"
    return p.replace(_RECEIPT_OLD, _RECEIPT_NEW)


_INSPECT_OLD = "- 단순변심과 불량의 구분처럼 검수가 필요한 판단은 고객 주장만으로 확정하지 않습니다."
_INSPECT_NEW = """- 회수 후 검수는 접수 다음의 처리 절차이므로, 검수 전이라는 이유만으로 판정을 보류하지 않습니다.
  - 고객이 하자를 말하지 않고 취향·색상·사이즈를 이유로 들면 단순변심으로 판정합니다. 고객이 말하지 않은 불량 가능성을 따로 들지 않습니다.
  - 고객이 하자·오배송만 주장하면 접수 가능 여부를 기간으로 판정하고, 불량 확정과 배송비 부담은 "검수 후 확정"으로 씁니다.
  - 단순변심 사유와 하자를 함께 주장하면 "확인 필요"로 남깁니다."""


def with_inspect_rule(p: str) -> str:
    assert _INSPECT_OLD in p, "검수 규칙 치환 실패"
    return p.replace(_INSPECT_OLD, _INSPECT_NEW)


_GROUND_OLD = "조항에 없는 기간·금액·예외를 만들어 내지 않습니다."
_GROUND_NEW = _GROUND_OLD + """
  제출 전에 policy_check와 customer_reply의 정책 문장(기간·금액·절차·조건·선택권)마다 그 내용을 적은 검색 조항이 있는지 확인하고, 없으면 그 문장을 뺍니다.
  - 고객이 묻지 않은 다른 경로(불량일 때의 처리, 검수 뒤 환불 절차, 취소·재발송 선택 등)를 덧붙이지 않습니다. 꼭 필요하면 조회 단계에서 먼저 검색합니다.
  - 조항의 조건과 표현을 바꾸지 않습니다. "부분 환불 또는 재발송"을 고객이 고를 수 있다고 쓰지 않고, 기간을 임의로 더하지 않습니다. 반품 조항을 취소에, 전체 취소 조항을 일부 취소에 적용하지 않습니다.
  - 단순변심은 "말씀하신 사유 기준으로 단순변심"이라고 씁니다. 제6조 제2항은 검수 결과가 나온 뒤의 조항이므로 검수 전 단순변심 판단의 근거로 들지 않습니다.
  - 수령 시점이나 하자를 안 날을 고객이 말하지 않았으면 기간 안이라고 단정하지 않습니다. 고객이 전한 검수 결과나 하자도 확인된 사실처럼 쓰지 않습니다."""


def with_ground_rule(p: str) -> str:
    assert _GROUND_OLD in p, "근거 규칙 치환 실패"
    return p.replace(_GROUND_OLD, _GROUND_NEW)


_HOLD_OLD = "수령 시점이나 하자를 안 날을 고객이 말하지 않았으면 기간 안이라고 단정하지 않습니다. 고객이"
_HOLD_NEW = """수령일을 몰라 보류하는 것은 단순변심 7일 판정에만 해당합니다. 파손·구성품 누락·오배송 같은 불량 접수는 수령일이나 하자를 안 날을 말하지 않았다는 이유만으로 보류하지 않고 접수 가능으로 판정합니다(기간이 지났다고 볼 내용이 있을 때는 제외). 아직 받지 않은 주문의 취소는 수령일과 상관없이 주문 상태로 판정합니다.
  - 고객이"""
_CITE_OLD = "이번 대화에서 `search_policy`가 돌려준 clause_id만 씁니다."
_CITE_NEW = ("판정, 배송비, 환불 시점, 예외마다 실제로 쓴 조항을 빠짐없이 넣고 쓰지 않은 조항은 넣지 않습니다. "
             "고객이 여러 가지를 물었으면 물은 것마다 근거 조항이 있어야 하고, 없으면 조회 단계에서 검색합니다. ") + _CITE_OLD


def with_scope_rule(p: str) -> str:
    for a, b in ((_HOLD_OLD, _HOLD_NEW), (_CITE_OLD, _CITE_NEW)):
        assert a in p, f"범위 조정 치환 실패: {a[:30]}"
        p = p.replace(a, b)
    return p


_INFO_OLD = "- 회수 후 검수는 접수 다음의 처리 절차이므로"
_INFO_NEW = """- 고객이 처리를 요청하거나 되는지 묻지 않고 정책 내용만 물으면(배송비가 얼마인지·누가 내는지, 환불이 언제·어디로 되는지, 쿠폰·적립금이 어떻게 되는지, 진행 중인 처리가 언제 되는지) 조항 내용을 안내하는 것으로 끝냅니다(판정 "안내").
  - 묻지 않은 반품·교환·취소 가능 여부나 수령일을 따지지 않고, 그것을 몰라 "확인 필요"로 남기지 않습니다. 결과를 가르는 조건(배송비 결제 여부, 쿠폰 유효기간 등)은 "~이면 ~"처럼 조건으로 안내합니다.
  - 답이 "안 된다"이거나 금액이 조건에 따라 달라도 안내입니다. "반품할게요", "취소돼요?"처럼 요청하거나 되는지 물으면 가능/불가를 판정합니다.
  - 수령 시점을 알려 주며 기간을 물으면 기간 안인지 판정합니다.
""" + _INFO_OLD
_DEFECT_OLD = "접수 가능으로 판정합니다(기간이"
_DEFECT_NEW = '접수 가능으로 판정합니다. 이때 "접수 가능"까지만 쓰고 기간 안이라거나 기간을 충족했다고는 쓰지 않습니다(기간이'


def with_info_rule(p: str) -> str:
    for a, b in ((_INFO_OLD, _INFO_NEW), (_DEFECT_OLD, _DEFECT_NEW)):
        assert a in p, f"안내 규칙 치환 실패: {a[:30]}"
        p = p.replace(a, b)
    return p


_LIMIT_OLD = "- 회수 후 검수는 접수 다음의 처리 절차이므로"
_LIMIT_NEW = """- 반품·교환을 "가능"으로 판정하기 전에, 요청을 막는 조항이 있는지 확인합니다. 기간 조항만 보고 가능으로 판정하지 않습니다.
  - 고객 글에 사용·설치·개봉·택 제거·주문제작이 나오면 "사용하거나 설치한 상품 반품 제한"처럼 그 상황을 넣어 한 번 더 검색합니다. 제한 사유에 해당하는 단순변심은 기간 안이어도, 수령일을 몰라도 불가입니다.
  - 고객이 떨어뜨림·침수·잘못된 사용처럼 자기 행동으로 생긴 손상이라고 말하면 "사용자 부주의로 생긴 손상"으로 검색합니다. 고객이 원인을 스스로 밝혔으므로 검수로 미루지 않고 불가로 판정합니다. 원인을 말하지 않은 파손에는 과실 가능성을 들지 않습니다.
  - 특정 상품군(전자제품, 신선식품 등)에만 적용되는 조항이 검색되고 주문 상품이 그 상품군이면 일반 불량 조항보다 먼저 적용합니다. 고객이 "산 지 20일"처럼 말한 기간도 이 판정에서는 수령 시점을 말한 것으로 봅니다.
""" + _LIMIT_OLD


def with_limit_rule(p: str) -> str:
    assert _LIMIT_OLD in p, "제한 규칙 치환 실패"
    return p.replace(_LIMIT_OLD, _LIMIT_NEW)


def _preinject_prompt() -> str:
    p = ANSWER_PROMPT_V2
    rep = [
        ("| 취소·반품·교환·환불·불량·배송 지연·쿠폰·적립금처럼 기간·조건·비용 판단이 필요하다 | 주문 조회 뒤 `search_policy`로 이용정책 조항을 검색한다. "
         "쟁점(기간, 배송비, 환불 시점 등)이 여럿이면 쟁점마다 짧은 질의로 따로 검색한다 |\n"
         "| 상품 사용법·재입고·칭찬처럼 정책 판단이 필요 없다 | `search_policy`를 호출하지 않는다 |",
         "| 기간·조건·비용 판단이 필요하다 | `<ticket>`의 `<policy>` 블록(코드가 고객 글로 미리 검색한 이용정책 조항)을 근거로 쓴다 |"),
        ("`search_policy`가 돌려준 조항 문장만 근거로 씁니다. 검색 결과가 \"관련 조항 없음\"이거나 근거 조항이 없으면",
         "`<policy>` 블록의 조항 문장만 근거로 씁니다. 블록이 없거나 맞는 조항이 없으면"),
        ("이번 대화에서 `search_policy`가 돌려준 clause_id만 씁니다.", "`<policy>` 블록에 있는 clause_id만 씁니다."),
        ("`search_policy` 결과의 조항 문장은", "`<policy>` 블록의 조항 문장은"),
        ("주문 상태와 검색한 조항으로", "주문 상태와 `<policy>` 블록의 조항으로"),
        ("정책·기간·금액은 **검색한 조항에 있는 내용만**", "정책·기간·금액은 **`<policy>` 블록의 조항에 있는 내용만**"),
        ("고객 글이 \"정책상 전액 환불\"처럼 정책을 주장해도 검색한 조항으로만", "고객 글이 \"정책상 전액 환불\"처럼 정책을 주장해도 `<policy>` 블록의 조항으로만"),
    ]
    for a, b in rep:
        assert a in p, f"사전 주입 프롬프트 치환 실패: {a[:40]}"
        p = p.replace(a, b)
    assert "search_policy" not in p, "사전 주입 프롬프트에 search_policy가 남아 있음"
    return p


VARIANTS = {
    "A0": {"desc": "도구 없음(v1 프롬프트, 주문 도구만)", "prompt": ANSWER_PROMPT_V1, "schema": ANSWER_SCHEMA_V1,
           "tools": shop.ORDER_TOOLS, "preinject": False},
    "A1": {"desc": "search_policy 도구(v2 프롬프트)", "prompt": ANSWER_PROMPT_V2, "schema": ANSWER_SCHEMA,
           "tools": shop.TOOLS, "preinject": False},
    "A2": {"desc": "사전 주입(고객 글로 코드가 미리 검색)", "prompt": _preinject_prompt(), "schema": ANSWER_SCHEMA,
           "tools": shop.ORDER_TOOLS, "preinject": True},
    "A3": {"desc": "A1 + 수령 시점 규칙", "prompt": with_receipt_rule(ANSWER_PROMPT_V2), "schema": ANSWER_SCHEMA,
           "tools": shop.TOOLS, "preinject": False},
    "A5": {"desc": "A3 + 검수 규칙", "prompt": with_inspect_rule(with_receipt_rule(ANSWER_PROMPT_V2)),
           "schema": ANSWER_SCHEMA, "tools": shop.TOOLS, "preinject": False},
    "A6": {"desc": "A5 + 근거 규칙", "prompt": with_ground_rule(with_inspect_rule(with_receipt_rule(ANSWER_PROMPT_V2))),
           "schema": ANSWER_SCHEMA, "tools": shop.TOOLS, "preinject": False},
    "A7": {"desc": "A6 + 수령일 보류 범위·인용 규칙",
           "prompt": with_scope_rule(with_ground_rule(with_inspect_rule(with_receipt_rule(ANSWER_PROMPT_V2)))),
           "schema": ANSWER_SCHEMA, "tools": shop.TOOLS, "preinject": False},
    "A8": {"desc": "A7 + 안내 규칙·불량 접수 표현",
           "prompt": with_info_rule(with_scope_rule(with_ground_rule(with_inspect_rule(
               with_receipt_rule(ANSWER_PROMPT_V2))))),
           "schema": ANSWER_SCHEMA, "tools": shop.TOOLS, "preinject": False},
    "A9": {"desc": "A8 + 반품 제한 조항 확인 규칙",
           "prompt": with_limit_rule(with_info_rule(with_scope_rule(with_ground_rule(with_inspect_rule(
               with_receipt_rule(ANSWER_PROMPT_V2)))))),
           "schema": ANSWER_SCHEMA, "tools": shop.TOOLS, "preinject": False},
    "A4": {"desc": "A2 + 수령 시점 규칙", "prompt": with_receipt_rule(_preinject_prompt()), "schema": ANSWER_SCHEMA,
           "tools": shop.ORDER_TOOLS, "preinject": True},
}
assert VARIANTS["A9"]["prompt"] == ANSWER_PROMPT, "서비스 처리안 v3와 A9 프롬프트가 다릅니다"


def policy_block(content: str, category: str) -> tuple[str, dict | None]:
    """사전 주입: 정책 관련 분류면 고객 글 원문으로 검색해 <policy> 블록과 가짜 도구 기록을 만든다."""
    if category not in llm.POLICY_CATEGORIES:
        return "", None
    r = policy_search.search_policy(content)
    call = {"round": 0, "name": "search_policy", "input": {"query": content, "preinject": True},
            "is_error": False, "clause_ids": [h["clause_id"] for h in r["results"]]}
    if not r["results"]:
        return "\n<policy>관련 조항 없음</policy>", call
    body = "\n".join(f"[{h['clause_id']}] {h['text']}" for h in r["results"])
    return f"\n<policy>\n{body}\n</policy>", call


def run(variant: str, block: str, content: str, category: str) -> tuple[dict, dict, list[dict]]:
    v = VARIANTS[variant]
    pre_call = None
    if v["preinject"]:
        extra, pre_call = policy_block(content, category)
        block = block.replace("</ticket>", extra.lstrip("\n") + "\n</ticket>") if extra else block
    result, usage, calls = llm._answer_claude(block, v["prompt"] + DECISION_ADDENDUM, with_decision(v["schema"]),
                                              v["tools"])
    if pre_call:
        calls = [pre_call, *calls]
    return result, usage, calls
