"""처리안 변형 (Phase 3 비교). 서비스 코드(llm._answer_claude)를 그대로 쓰고 프롬프트·스키마·도구만 바꾼다.

A0 도구 없음   : 처리안 v1 프롬프트(정책 DB 없음) + 주문 도구만
A1 검색 도구   : 처리안 v2(서비스) + 주문 도구 + search_policy
A2 사전 주입   : 정책 관련 분류면 코드가 고객 글로 미리 검색해 <policy> 블록으로 넣음 + 주문 도구만

세 변형 모두 같은 판정 필드(policy_decision, 평가용)를 스키마와 프롬프트 끝에 붙인다.
"""
import copy

from app import llm, policy_search, shop
from app.prompts import ANSWER_PROMPT, ANSWER_PROMPT_V1, ANSWER_SCHEMA, ANSWER_SCHEMA_V1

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


def _preinject_prompt() -> str:
    p = ANSWER_PROMPT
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
    "A1": {"desc": "search_policy 도구(v2 서비스 프롬프트)", "prompt": ANSWER_PROMPT, "schema": ANSWER_SCHEMA,
           "tools": shop.TOOLS, "preinject": False},
    "A2": {"desc": "사전 주입(고객 글로 코드가 미리 검색)", "prompt": _preinject_prompt(), "schema": ANSWER_SCHEMA,
           "tools": shop.ORDER_TOOLS, "preinject": True},
}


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
