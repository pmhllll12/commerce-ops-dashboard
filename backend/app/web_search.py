"""Tavily API 웹 검색 (FDE 실습 05의 web_search 도구를 이 프로젝트에 맞게 옮김).

Tavily도 공식 MCP 서버가 있지만, 실습 취지대로 Tavily "API"를 감싸 우리 MCP 서버의 도구로 만든다.
택배사 지연·휴무 공지처럼 주문 DB와 이용정책에 없는 외부 사실을 확인하는 용도이고,
반품·환불 같은 정책 판단의 근거로는 쓰지 않는다(그건 search_policy).

- 키: `TAVILY_API_KEY` (backend/.env 또는 프로젝트 루트 .env, https://www.tavily.com)
- 키가 없으면 도구 자체를 Agent에 등록하지 않는다(`available()` = False). 기존 채팅 동작·평가에 영향 없음.
"""
import json
import os

from . import llm  # noqa: F401  llm을 불러오면 backend/.env 가 읽힌다

MAX_RESULTS = 5
SNIPPET_CHARS = 300

TOOL = {
    "name": "web_search",
    "description": (
        "웹에서 최신 외부 정보를 검색합니다. 택배사 배송 지연·휴무 공지, 공휴일 배송 일정처럼 주문 DB와 "
        "이용정책에 없는 외부 사실을 상담원이 물을 때만 씁니다. 반품·교환·환불·취소 판단의 근거로는 쓰지 않습니다"
        "(그건 search_policy). 결과는 제목·URL·요약 최대 5건입니다."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "query": {"type": "string", "description": "검색어. 예: CJ대한통운 배송 지연 공지"},
            "max_results": {"type": "integer", "minimum": 1, "maximum": MAX_RESULTS, "description": "최대 결과 수 (기본 3)"},
        },
        "required": ["query"],
    },
}

_client = None


def available() -> bool:
    return bool(os.getenv("TAVILY_API_KEY", "").strip())


def _tavily():
    global _client
    if _client is None:
        from tavily import TavilyClient
        _client = TavilyClient(api_key=os.environ["TAVILY_API_KEY"].strip())
    return _client


def search(query: str, max_results: int = 3) -> tuple[str, bool]:
    """(tool_result 문자열, is_error)"""
    query = (query or "").strip()
    if not query:
        return "검색어(query)가 비어 있습니다.", True
    if not available():
        return "웹 검색을 쓸 수 없습니다: TAVILY_API_KEY가 설정되지 않았습니다.", True
    n = max(1, min(int(max_results or 3), MAX_RESULTS))
    try:
        res = _tavily().search(query=query, max_results=n)
    except Exception as e:  # 네트워크·키·한도 오류는 모델이 읽을 수 있는 오류로
        return f"웹 검색 실패: {type(e).__name__}", True
    rows = [{"title": r.get("title", ""), "url": r.get("url", ""), "content": (r.get("content") or "")[:SNIPPET_CHARS]}
            for r in res.get("results", [])]
    return (json.dumps(rows, ensure_ascii=False), False) if rows else ("검색 결과가 없습니다.", False)
