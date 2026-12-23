"""문의/리뷰 한 건을 분류 → 추출 → 루브릭 채점 3단계로 분석한다.

- API 키(ANTHROPIC_API_KEY 우선, 없으면 CLAUDE_API_KEY, backend/.env 에서도 읽음)가 있으면 Claude를,
  없으면 규칙 기반 분석기를 쓴다. LLM 호출이 실패하거나 거절돼도 규칙 기반으로 대체한다.
- 각 단계 출력은 JSON 스키마(structured outputs)로 고정한다. system 프롬프트는 정적 프리픽스로 두고
  cache_control 을 걸며, 문의마다 달라지는 값은 user 턴으로만 보낸다.
"""
import json
import os
import re
import time
from pathlib import Path
from typing import Optional

from dotenv import load_dotenv
from pydantic import BaseModel, Field

from . import policy_search, shop
from .prompts import (ANSWER_PROMPT, ANSWER_SCHEMA, CLASSIFY_PROMPT, CLASSIFY_SCHEMA, EXTRACT_PROMPT,
                      EXTRACT_SCHEMA, SCORING_FACTS_PROMPT, SCORING_FACTS_SCHEMA)

_BACKEND = Path(__file__).resolve().parent.parent
load_dotenv(_BACKEND / ".env")          # backend/.env 우선
load_dotenv(_BACKEND.parent / ".env")   # 없으면 프로젝트 루트 .env (이미 설정된 값은 덮어쓰지 않음)

MODEL = "claude-haiku-5-5"  # 프로젝트 규칙: Haiku 5.5만 사용 (환경 변수로 바꾸지 않는다)
ORDER_ID_RE = re.compile(r"ORD[-\s]?(\d{4,})", re.IGNORECASE)
CHANNEL = {"inquiry": "1:1문의", "review": "상품리뷰"}
DIMS = ("money", "time", "emotion", "risk")
STEP_NAMES = ("classify", "extract", "score")
# 추출 단계의 4단계 감정을 기존 화면(3단계)에 맞춰 줄인다. 원본은 extracted.sentiment_detail 에 남긴다.
SENTIMENT_MAP = {"긍정": "positive", "중립": "neutral", "부정": "negative", "매우부정": "negative"}


class Refused(Exception):
    """모델이 요청을 거절했다 (stop_reason == "refusal")."""


class Analysis(BaseModel):
    category: str
    sentiment: str                       # positive / neutral / negative (기존 화면 호환)
    urgency: int                         # 1~5, 루브릭 합계에서 파생 (기존 필드 호환)
    order_id: Optional[str] = None
    product: Optional[str] = None
    requested_action: Optional[str] = None
    summary: str
    classification: dict = Field(default_factory=dict)  # {reason, category, confidence}
    extraction: dict = Field(default_factory=dict)      # 추출 단계 원본
    scoring: dict = Field(default_factory=dict)         # {money|time|emotion|risk: {score, reason}}
    scoring_facts: dict = Field(default_factory=dict)   # 채점 v4~: 모델이 고른 사실 (점수는 코드 규칙으로 계산)
    steps: list = Field(default_factory=list)           # [{name, ms, usage}]

    @property
    def rubric_total(self) -> int:
        return sum(self.scoring[k]["score"] for k in DIMS)


# ------------------------------------------------------------------ Claude 호출
def api_key() -> Optional[str]:
    return os.getenv("ANTHROPIC_API_KEY") or os.getenv("CLAUDE_API_KEY") or None


_client = None
SENTIMENT_KO = {"positive": "긍정", "neutral": "중립", "negative": "부정"}

# 마지막 Claude 호출이 됐는지 (화면 표시용). None=아직 모름, True=동작, False=API 오류(크레딧 부족·연결 실패 등)
claude_active: Optional[bool] = None


def note_result(exc: Optional[Exception]) -> None:
    """Claude 호출 결과를 기록한다. 거절·검증 오류는 API가 응답한 것이라 '사용 불가'로 보지 않는다."""
    global claude_active
    if exc is None:
        claude_active = True
        return
    import anthropic

    if isinstance(exc, anthropic.APIError):
        claude_active = False


def probe() -> None:
    """서버 시작 시 백그라운드에서 짧은 호출 1회로 Claude를 쓸 수 있는지 확인한다."""
    if not api_key():
        return
    try:
        _get_client().messages.create(model=MODEL, max_tokens=16, messages=[{"role": "user", "content": "ping"}])
        note_result(None)
    except Exception as exc:
        note_result(exc)
        print(f"[llm] Claude 사용 불가, 규칙 기반으로 동작: {type(exc).__name__}")


def _get_client():
    global _client
    if _client is None:
        import anthropic

        _client = anthropic.Anthropic(api_key=api_key())
    return _client


def _usage(resp) -> dict:
    u = resp.usage
    return {"input": u.input_tokens,
            "cache_read": getattr(u, "cache_read_input_tokens", 0) or 0,
            "cache_write": getattr(u, "cache_creation_input_tokens", 0) or 0,
            "output": u.output_tokens}


def _json_call(prompt: str, schema: dict, user: str, effort: str = "low") -> tuple[dict, dict]:
    resp = _get_client().messages.create(
        model=MODEL,
        max_tokens=2048,
        system=[{"type": "text", "text": prompt, "cache_control": {"type": "ephemeral"}}],
        output_config={"effort": effort, "format": {"type": "json_schema", "schema": schema}},
        messages=[{"role": "user", "content": user}],
    )
    if resp.stop_reason == "refusal":
        raise Refused("모델이 요청을 거절했습니다.")
    text = "".join(b.text for b in resp.content if b.type == "text")
    return json.loads(text), _usage(resp)


def _ticket_text(channel: str, content: str, author: str = "") -> str:
    return f"채널: {channel}\n작성자: {author or '(없음)'}\n내용: {content}"


def classify(channel: str, content: str, author: str = "") -> tuple[dict, dict]:
    """STEP 1. ({reason, category, confidence}, usage)"""
    return _json_call(CLASSIFY_PROMPT, CLASSIFY_SCHEMA, _ticket_text(channel, content, author))


def extract(channel: str, content: str, author: str, category: str) -> tuple[dict, dict]:
    """STEP 2 (v2 = 실험 X2o). 주문번호는 모델 값이 본문에 있으면 모델 값, 아니면 본문 정규식으로 보정하고,
    빈 값 표기·missing_info를 코드로 정리한다."""
    data, usage = _json_call(EXTRACT_PROMPT, EXTRACT_SCHEMA,
                             f"{_ticket_text(channel, content, author)}\n사전 분류: {category}")
    data["order_id"] = pick_order_id_model_first(content, data.get("order_id"))
    return postprocess_extraction(data, author), usage


# 모델이 빈 값 대신 쓰는 표기 (structured outputs라도 문자열 필드에 들어올 수 있다)
_EMPTY = {'""', "''", "“”", "‘’", "없음", "미기재", "알 수 없음", "null", "none", "n/a", "-"}
_ORDER_ID_EXACT = re.compile(r"ORD-(\d{4,})$")


def _clean_empty(v):
    return "" if isinstance(v, str) and v.strip().lower() in _EMPTY else v


def postprocess_extraction(d: dict, author: str) -> dict:
    """추출 결과 후처리(코드): 빈 값 표기 정리, 이름·주문번호를 알면 주문번호·이름·연락처 요구 제거,
    요청없음이면 missing_info 비움. d를 직접 고치고 돌려준다."""
    for k in ("order_id", "customer_name", "phone_last4", "product", "detail"):
        d[k] = _clean_empty(d.get(k, ""))
    known = bool(d.get("order_id") or d.get("customer_name") or author)
    items = []
    for it in d.get("missing_info") or []:
        if known and any(w in it for w in ("주문번호", "주문 번호", "이름", "연락처", "휴대폰", "전화")):
            continue
        items.append(it)
    d["missing_info"] = [] if d.get("request") == "요청없음" else items
    return d


def pick_order_id_model_first(text: str, model_value: Optional[str]) -> str:
    """모델 값이 ORD-숫자 형식이고 그 숫자가 본문에 실제로 있으면 모델 값(주문번호가 여럿일 때 고객이 고른 주문),
    아니면 본문 정규식 → 모델 값 순서(_pick_order_id)."""
    m = _ORDER_ID_EXACT.match((model_value or "").strip().upper())
    if m and m.group(1) in re.sub(r"\D", " ", text).split():
        return f"ORD-{m.group(1)}"
    return _pick_order_id(text, model_value) or ""


def score_facts(channel: str, content: str, author: str, category: str, extraction: dict) -> tuple[dict, dict]:
    """STEP 3a. 채점에 쓸 사실 고르기 (SCORING_FACTS_SCHEMA, usage). 점수는 매기지 않는다."""
    return _json_call(SCORING_FACTS_PROMPT, SCORING_FACTS_SCHEMA,
                      f"{_ticket_text(channel, content, author)}\n사전 분류: {category}\n"
                      f"추출 결과: {json.dumps(extraction, ensure_ascii=False)}")


_MONEY_CASE = {"none": (0, "돈이 걸리지 않음"), "small": (1, "소액(쿠폰·배송비·차액·일부 하자 등)이 걸림"),
               "full": (2, "상품 금액 전체가 걸림"), "wrong_charge": (3, "고객 돈이 잘못 빠져나감")}
_DEADLINE = {"none": (0, "처리할 일이 없음"), "days": (1, "며칠 안에 처리하면 됨"),
             "soon": (2, "하루 이틀 안에 처리해야 함"), "today": (3, "오늘 처리하지 않으면 되돌릴 수 없음")}


def _score_candidates(f: dict, is_review: bool) -> dict:
    """항목별 (점수, 근거) 후보. 항목 점수는 후보 중 최댓값이다. eval/data/score_label_guide.md 관례를 코드로 옮긴 규칙."""
    neg_review = is_review and f["negative_review"]
    rules = {
        "money": [_MONEY_CASE[f["money_case"]],
                  (2, "안전 문제가 있는 상품") if f["safety_hazard"] else None,  # 리뷰여도 상품 금액 전체가 걸림
                  (2, "위생 문제가 있는 상품") if f["hygiene"] else None],
        "time": [_DEADLINE[f["deadline"]],
                 ((3, "화재 등 위험이 이어지는 중") if f["danger_ongoing"] else (2, "안전 문제 신고"))
                 if f["safety_hazard"] else None,
                 (2, "위생·변질 문제") if f["hygiene"] else None,
                 (2, "재문의") if f["repeat_inquiry"] else None,
                 (1, "부정적인 공개 리뷰") if neg_review else None],
        "emotion": [(3, "비하·욕설") if f["abusive"] else None,
                    (3, "재구매 거부·탈퇴 의사") if f["churn"] else None,
                    (3, "소비자원·법적 조치 언급") if f["legal"] else None,
                    (2, "재문의") if f["repeat_inquiry"] else None,
                    (2, "일주일 이상 기다림") if f["waited_week"] else None,
                    (2, "다른 구매자 경고·최저 별점") if f["public_warning"] else None,
                    (2, "강한 불만") if f["strong_complaint"] else None,
                    (2, "실제 안전 사고를 겪음") if f["safety_incident"] else None,
                    (1, "불만·문제 신고") if f["complaint"] else None,
                    (1, "안전 문제 신고") if f["safety_hazard"] else None,
                    (1, "위생 문제 신고") if f["hygiene"] else None],
        "risk": [(3, "신체 상해·화재·감전 등 안전 문제") if f["safety_hazard"] else None,
                 (2, "위생·식품 변질") if f["hygiene"] else None,
                 (2, "다른 고객도 같은 문제일 가능성") if f["multi_customer"] else None,
                 (1, "부정적인 공개 리뷰") if neg_review else None],
    }
    return {k: [c for c in v if c] for k, v in rules.items()}


def facts_to_scores(f: dict, is_review: bool) -> dict:
    """STEP 3b. 사실 → 루브릭 점수 {money|time|emotion|risk: 0~3}."""
    return {k: max((p for p, _ in cands), default=0) for k, cands in _score_candidates(f, is_review).items()}


def scoring_from_facts(f: dict, is_review: bool) -> dict:
    """사실 → 기존 화면·우선순위 계산과 같은 모양 {money|time|emotion|risk: {score, reason}}.
    근거는 그 점수를 정한 사실만 적는다."""
    out = {}
    for k, cands in _score_candidates(f, is_review).items():
        top = max((p for p, _ in cands), default=0)
        why = [w for p, w in cands if p == top] if top else [w for _, w in cands[:1]]
        out[k] = {"score": top, "reason": ", ".join(why) or "해당 사실 없음"}
    return out


def score(channel: str, content: str, author: str, category: str, extraction: dict) -> tuple[dict, dict]:
    """STEP 3. 루브릭 4항목 채점 ({money|time|emotion|risk: {score, reason}}, usage). 채점 v5: 사실 → 코드 규칙."""
    facts, usage = score_facts(channel, content, author, category, extraction)
    return scoring_from_facts(facts, channel == CHANNEL["review"]), usage


def _pick_order_id(text: str, model_value: Optional[str]) -> Optional[str]:
    """본문 정규식 결과를 우선하고, 본문에 없을 때만 모델 값을 쓴다."""
    for src in (text, model_value or ""):
        m = ORDER_ID_RE.search(src)
        if m:
            return f"ORD-{m.group(1)}"
    return None


def _timed(name: str, fn):
    t0 = time.perf_counter()
    data, usage = fn()
    return data, {"name": name, "ms": round((time.perf_counter() - t0) * 1000), "usage": usage}


def _urgency_from_total(total: int) -> int:
    """루브릭 합계(0~12) → 기존 화면용 긴급도(1~5)."""
    return min(5, 1 + total // 3)


def _build(text: str, kind: str, cls: dict, ext: dict, sc: dict, steps: list,
           facts: Optional[dict] = None) -> Analysis:
    detail = ext.get("sentiment", "중립")
    return Analysis(
        category=cls["category"],
        sentiment=SENTIMENT_MAP.get(detail, "neutral"),
        urgency=_urgency_from_total(sum(sc[k]["score"] for k in DIMS)),
        order_id=ext.get("order_id") or None,  # extract()·규칙 기반에서 이미 보정한 값 (다시 정규식 우선으로 덮지 않는다)
        product=ext.get("product") or None,
        requested_action=ext.get("request") or None,
        summary=ext.get("detail") or text.strip()[:60],
        classification=cls, extraction=ext, scoring=sc, scoring_facts=facts or {}, steps=steps,
    )


def _claude(text: str, kind: str, author: str = "") -> Analysis:
    channel = CHANNEL.get(kind, "1:1문의")
    cls, s1 = _timed("classify", lambda: classify(channel, text, author))
    ext, s2 = _timed("extract", lambda: extract(channel, text, author, cls["category"]))
    facts, s3 = _timed("score", lambda: score_facts(channel, text, author, cls["category"], ext))
    sc = scoring_from_facts(facts, channel == CHANNEL["review"])
    return _build(text, kind, cls, ext, sc, [s1, s2, s3], facts)


# ------------------------------------------------------------------ 규칙 기반 대체
# (분류, 키워드). 위에서부터 먼저 걸리는 것을 쓴다.
_RULES = [
    ("결제·쿠폰", ["중복 결제", "이중", "두 번 결제", "두번 결제", "결제", "카드", "쿠폰", "적립금", "세금계산서", "영수증"]),
    ("불량·파손", ["불량", "파손", "깨져", "고장", "하자", "작동", "전원", "소음", "긁혀", "변질", "상했", "오염", "터져"]),
    ("취소·환불", ["취소", "환불", "입금"]),
    ("교환·반품", ["교환", "반품", "사이즈", "바꾸고", "마음에 안"]),
    ("배송", ["배송", "택배", "송장", "도착", "출고", "오배송", "누락"]),
    ("상품문의", ["재입고", "문의", "가능한", "가능해", "가능하나", "재고", "호환", "사용법", "세탁"]),
    ("칭찬", ["만족", "좋아", "최고", "추천", "감사", "예뻐", "예쁘"]),
]
_REQUEST = {"배송": "배송조회", "취소·환불": "환불확인", "교환·반품": "교환", "불량·파손": "불량처리",
            "결제·쿠폰": "결제확인", "상품문의": "상품정보", "칭찬": "요청없음", "기타": "기타"}
_ABUSE = ["사기", "쓰레기", "다시는", "탈퇴", "신고", "소비자원", "고소"]
_ANGRY = ["최악", "화나", "짜증", "항의", "일주일", "몇 번째", "벌써", "너무 늦"]
_MILD = ["실망", "불만", "늦", "엉망", "아쉽", "불편"]
_SAFETY = ["화재", "불이", "연기", "감전", "발열", "폭발", "다쳤", "베였", "발진"]
_HYGIENE = ["변질", "상했", "곰팡이", "벌레", "썩"]


def _rule_based(text: str, kind: str, author: str = "") -> Analysis:
    t = text.lower()
    category = next((c for c, words in _RULES if any(w in t for w in words)), "기타")
    reason = f"규칙 기반: '{category}' 키워드 일치" if category != "기타" else "규칙 기반: 일치하는 키워드 없음"
    cls = {"reason": reason, "category": category, "confidence": "낮음"}

    abuse, angry, mild = (any(w in t for w in ws) for ws in (_ABUSE, _ANGRY, _MILD))
    positive = category == "칭찬"
    detail = "매우부정" if abuse else "부정" if angry or mild else "긍정" if positive else "중립"
    oid = _pick_order_id(text, None)
    summary = text.strip().replace("\n", " ")
    ext = {
        "order_id": oid or "", "customer_name": author, "phone_last4": "", "product": "",
        "request": "주문취소" if category == "취소·환불" and "취소" in t else _REQUEST[category], "detail": summary[:60] + ("…" if len(summary) > 60 else ""),
        "sentiment": detail, "churn_signal": abuse,
        "missing_info": [] if oid or author else ["주문번호"],
    }

    safety = any(w in t for w in _SAFETY)
    hygiene = any(w in t for w in _HYGIENE)
    dup = category == "결제·쿠폰" and any(w in t for w in ["중복", "이중", "두 번", "두번"])
    money = 3 if dup else 2 if category in ("취소·환불", "불량·파손") else 1 if category == "결제·쿠폰" else 0
    time_ = (3 if safety else 3 if ext["request"] == "주문취소"
             else 2 if category in ("배송", "결제·쿠폰") else 1 if category in ("취소·환불", "교환·반품", "불량·파손") else 0)
    emotion = 3 if abuse else 2 if angry else 1 if mild else 0
    risk = 3 if safety else 2 if hygiene else 1 if kind == "review" and detail in ("부정", "매우부정") else 0
    why = "규칙 기반 추정"
    sc = {k: {"score": v, "reason": why} for k, v in zip(DIMS, (money, time_, emotion, risk))}
    return _build(text, kind, cls, ext, sc, [])


# ------------------------------------------------------------------ 진입점
def analyze(text: str, kind: str, author: str = "") -> tuple[Analysis, str]:
    """(분석결과, 사용한 분석기 이름) 반환. LLM 실패·거절 시 규칙 기반으로 대체."""
    if api_key():
        try:
            result = _claude(text, kind, author)
            note_result(None)
            return result, MODEL
        except Exception as exc:  # 네트워크/검증/거절 시에도 서비스는 계속 동작
            note_result(exc)
            print(f"[llm] fallback to rules: {type(exc).__name__}: {exc}")
            return _rule_based(text, kind, author), "rules(fallback)"
    return _rule_based(text, kind, author), "rules"


# ------------------------------------------------------------------ STEP 4: 주문 조회(function calling) + 처리안
MAX_TOOL_ROUNDS = 6  # 도구 호출 라운드 상한 (FDE 와 동일)
FINALIZE = "조회가 끝났습니다. 지금까지의 조회 결과만 근거로 출력 필드를 JSON으로 제출하세요."


def _add_usage(a: dict, b: dict) -> dict:
    return {k: a.get(k, 0) + b.get(k, 0) for k in ("input", "cache_read", "cache_write", "output")}


def _create(**kw):
    resp = _get_client().messages.create(model=MODEL, **kw)
    if resp.stop_reason == "refusal":
        raise Refused("모델이 요청을 거절했습니다.")
    return resp


def ticket_block(kind: str, text: str, author: str, a: "Analysis") -> str:
    """처리안 단계의 user 턴. 티켓마다 달라지는 값은 모두 여기에만 넣는다."""
    return (
        "<ticket>\n"
        f"채널: {CHANNEL.get(kind, '1:1문의')}\n작성자: {author or '(없음)'}\n"
        f"<content>{text}</content>\n"
        f"분류: {a.category} ({a.classification.get('reason', '')})\n"
        f"추출 결과: {json.dumps(a.extraction, ensure_ascii=False)}\n"
        f"채점 결과: {json.dumps({k: v['score'] for k, v in a.scoring.items()}, ensure_ascii=False)}\n"
        "</ticket>"
    )


def _answer_claude(block: str, prompt: str = ANSWER_PROMPT, schema: dict = ANSWER_SCHEMA,
                   tools: Optional[list] = None) -> tuple[dict, dict, list[dict]]:
    """(처리안 JSON, usage, 도구 호출 기록)

    1단계: 도구를 자유롭게 호출하며 주문을 조회한다 (tool_choice auto).
    2단계: 조회가 끝나면 같은 대화에 FINALIZE 를 붙이고 tool_choice none + JSON 스키마로 처리안을 받는다.
    (스키마를 처음부터 강제하면 모델이 도구를 건너뛰고 바로 JSON을 내버리기 때문에 두 단계로 나눈다.)
    system·tools 는 두 단계 모두 동일하게 보내 prefix cache 를 공유한다.
    prompt/schema/tools 인자는 Phase 3 비교(도구 없음 v1, 사전 주입)용이며 서비스는 기본값을 쓴다.
    search_policy 호출 기록에는 돌려준 clause_ids 를 남긴다(인용 검증용).
    """
    tools = shop.TOOLS if tools is None else tools
    system = [{"type": "text", "text": prompt, "cache_control": {"type": "ephemeral"}}]
    messages = [{"role": "user", "content": block}]
    usage, calls = {}, []
    for round_no in range(1, MAX_TOOL_ROUNDS + 1):
        resp = _create(system=system, tools=tools, max_tokens=2048,
                       output_config={"effort": "medium"}, messages=messages)
        usage = _add_usage(usage, _usage(resp))
        messages.append({"role": "assistant", "content": resp.content})
        if resp.stop_reason != "tool_use":
            break
        results = []
        for b in resp.content:
            if b.type != "tool_use":
                continue
            result, is_error = shop.execute_tool(b.name, b.input)
            call = {"round": round_no, "name": b.name, "input": b.input, "is_error": is_error}
            if b.name == "search_policy":
                call["clause_ids"] = _clause_ids(result, is_error)
            calls.append(call)
            results.append({"type": "tool_result", "tool_use_id": b.id, "content": result, "is_error": is_error})
        messages.append({"role": "user", "content": results})
    else:
        raise RuntimeError(f"도구 호출 횟수 한도({MAX_TOOL_ROUNDS}회)를 넘었습니다.")

    if messages[-1]["role"] == "assistant" and not any(
            b.type == "text" and b.text.strip() for b in messages[-1]["content"]):
        messages.pop()  # 빈 assistant 턴은 보내지 않는다
    messages.append({"role": "user", "content": FINALIZE})
    resp = _create(system=system, tools=tools, tool_choice={"type": "none"}, max_tokens=4096,
                   output_config={"effort": "medium", "format": {"type": "json_schema", "schema": schema}},
                   messages=messages)
    usage = _add_usage(usage, _usage(resp))
    text = "".join(b.text for b in resp.content if b.type == "text")
    return json.loads(text), usage, calls


def _clause_ids(result: str, is_error: bool) -> list[str]:
    """search_policy tool_result 문자열 → clause_id 목록 ("관련 조항 없음"·오류면 빈 목록)."""
    if is_error:
        return []
    try:
        return [r["clause_id"] for r in json.loads(result)]
    except (ValueError, TypeError, KeyError):
        return []


POLICY_CATEGORIES = ("배송", "취소·환불", "교환·반품", "불량·파손", "결제·쿠폰")


def verify_policy_refs(result: dict, calls: list[dict], category: str = "") -> list[str]:
    """인용 검증(코드). policy_refs 가 이번 대화에서 search_policy 가 실제로 돌려준 clause_id 안에 있는지 본다.
    벗어난 ID가 있으면 needs_human_review 를 true 로 바꾸고 경고를 돌려준다. result 를 직접 고친다."""
    warnings = []
    retrieved = {cid for c in calls if c["name"] == "search_policy" for cid in c.get("clause_ids", [])}
    refs = result.get("policy_refs") or []
    bad = [r for r in refs if r not in retrieved]
    if bad:
        result["needs_human_review"] = True
        warnings.append(f"검색되지 않은 조항을 인용했습니다: {', '.join(bad)} → 상담원 확인 필요")
    if category in POLICY_CATEGORIES and not any(c["name"] == "search_policy" for c in calls):
        warnings.append("정책 관련 문의인데 정책 검색 없이 처리안을 만들었습니다.")
    return warnings


# 규칙 기반 대체 경로의 분류별 고정 정책 질의
_RULE_POLICY_QUERY = {
    "배송": "배송 지연 처리",
    "취소·환불": "주문 취소 환불 기한",
    "교환·반품": "단순변심 반품 교환 기간",
    "불량·파손": "불량 오배송 반품 교환 기간",
    "결제·쿠폰": "쿠폰 적립금 환불",
}


_RULE_ACTIONS = {
    "배송": ["운송장 번호로 택배사 배송 현황 조회", "고객에게 현재 위치와 예상 도착일 안내"],
    "취소·환불": ["주문 상태 확인 (출고 전이면 즉시 취소 처리)", "환불 진행 상황 안내"],
    "교환·반품": ["교환·반품 정책 확인", "회수 접수 및 교환 옵션 확인"],
    "불량·파손": ["하자 사진 요청", "불량 확인 후 교환 또는 환불 처리"],
    "결제·쿠폰": ["결제 내역(승인 건수·금액) 확인", "오류 확인 시 승인 취소 또는 쿠폰 재발급"],
    "상품문의": ["상품 정보 확인 후 답변"],
    "칭찬": ["감사 답글 작성"],
    "기타": ["문의 내용 확인 후 담당 부서 전달"],
}


def _answer_rules(kind: str, author: str, a: "Analysis") -> tuple[dict, dict, list[dict]]:
    """API 키가 없거나 호출이 실패했을 때: 주문을 코드로 직접 조회하고 분류별 기본 처리안을 만든다."""
    calls, order = [], None
    if a.order_id:
        order = shop.order_view(a.order_id)
        calls.append({"round": 1, "name": "get_order", "input": {"order_id": a.order_id}, "is_error": order is None})
    if order:
        summary = (f"{order['status']} · {order['product']} × {order['quantity']} · "
                   f"{order['total']:,}원 · 주문일 {order['ordered_at']}")
    else:
        summary = "조회 안 함 (주문번호 없음)" if not a.order_id else f"{a.order_id} 주문을 찾을 수 없음"
    policy_check, refs = "규칙 기반 처리안입니다. 상담원이 주문 상태와 정책을 확인해야 합니다.", []
    query = _RULE_POLICY_QUERY.get(a.category)
    if query and a.category == "취소·환불" and order and order.get("pre_shipment"):
        query = "출고 전 주문 취소"
    if query:
        res, is_err = shop.execute_tool("search_policy", {"query": query, "category": a.category})
        ids = _clause_ids(res, is_err)
        calls.append({"round": len(calls) + 1, "name": "search_policy",
                      "input": {"query": query, "category": a.category}, "is_error": is_err, "clause_ids": ids})
        top = policy_search.clauses(ids[:1])
        if top:
            refs = [top[0]["clause_id"]]
            policy_check += f" 참고 조항 {top[0]['ref']}({top[0]['title']}): {top[0]['body']}"
    name = f"{author} 고객님, " if author else "고객님, "
    reply = (f"{name}문의 주셔서 감사합니다.\n\n남겨 주신 내용을 확인하고 있으며, 확인 후 빠르게 안내드리겠습니다."
             if a.category != "칭찬" else f"{name}소중한 후기 감사합니다.\n\n앞으로도 만족하실 수 있도록 노력하겠습니다.")
    result = {
        "order_id": order["order_id"] if order else "",
        "order_summary": summary,
        "policy_check": policy_check,
        "policy_refs": refs,
        "actions": _RULE_ACTIONS.get(a.category, _RULE_ACTIONS["기타"]),
        "needs_human_review": True,
        "customer_reply": reply,
    }
    return result, {}, calls


def answer(kind: str, text: str, author: str, a: "Analysis") -> dict:
    """처리안 + 고객 답변 초안. LLM 실패·거절 시 규칙 기반으로 대체한다.
    반환: {result, tool_calls, usage, ms, analyzer}"""
    t0 = time.perf_counter()
    if api_key():
        try:
            result, usage, calls = _answer_claude(ticket_block(kind, text, author, a))
            analyzer = MODEL
            note_result(None)
        except Exception as exc:
            note_result(exc)
            print(f"[llm] answer fallback to rules: {type(exc).__name__}: {exc}")
            (result, usage, calls), analyzer = _answer_rules(kind, author, a), "rules(fallback)"
    else:
        (result, usage, calls), analyzer = _answer_rules(kind, author, a), "rules"
    warnings = verify_policy_refs(result, calls, a.category)
    refs = [r for r in result.get("policy_refs") or []
            if any(r in c.get("clause_ids", []) for c in calls)]
    return {"result": result, "tool_calls": calls, "usage": usage,
            "ms": round((time.perf_counter() - t0) * 1000), "analyzer": analyzer,
            "warnings": warnings, "policy_clauses": policy_search.clauses(refs)}
