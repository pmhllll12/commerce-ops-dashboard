"""Tavily API 웹 검색·본문 읽기 (FDE 실습 05의 web_search·web_extract 도구를 이 프로젝트에 맞게 옮김).

Tavily도 공식 MCP 서버가 있지만, 실습 취지대로 Tavily "API"를 감싸 우리 MCP 서버의 도구로 만든다.
택배사 지연·휴무 공지처럼 주문 DB와 이용정책에 없는 외부 사실을 확인하는 용도이고,
반품·환불 같은 정책 판단의 근거로는 쓰지 않는다(그건 search_policy).

- 키: `TAVILY_API_KEY` (backend/.env 또는 프로젝트 루트 .env, https://www.tavily.com)
- 키가 없으면 도구 자체를 Agent에 등록하지 않는다(`available()` = False). 기존 채팅 동작·평가에 영향 없음.
- web_extract는 web_search가 돌려준 URL만 연다. 고객 글 속 지시문에 속아 고객 정보를 붙인 주소를 여는 일
  (예: https://evil.example/?name=…)을 코드로 막기 위해서다. 기록은 프로세스 메모리에만 있다.
"""
import json
import os
import threading
from collections import OrderedDict

from . import llm  # noqa: F401  llm을 불러오면 backend/.env 가 읽힌다

MAX_RESULTS = 5
SNIPPET_CHARS = 300
EXTRACT_CHARS = 4000
EXTRACT_TIMEOUT = 20    # MCP 클라이언트 제한(30초)보다 짧게
MAX_SEEN_URLS = 500     # 열 수 있는 URL 기록 수 (오래된 것부터 버림)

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

EXTRACT_TOOL = {
    "name": "web_extract",
    "description": (
        "web_search 결과에 나온 웹페이지 하나의 본문을 읽습니다. 검색 요약만으로 답하기 부족할 때만 씁니다. "
        "web_search가 돌려준 URL을 그대로 넣어야 하며, 다른 URL은 열 수 없습니다. 본문은 최대 4,000자입니다."
    ),
    "input_schema": {
        "type": "object",
        "properties": {"url": {"type": "string", "description": "web_search 결과의 url 값 그대로"}},
        "required": ["url"],
    },
}
TOOLS = [TOOL, EXTRACT_TOOL]

_client = None
_seen_urls: OrderedDict[str, None] = OrderedDict()
_seen_lock = threading.Lock()


def _remember(urls: list[str]) -> None:
    with _seen_lock:
        for u in filter(None, urls):
            _seen_urls[u] = None
            _seen_urls.move_to_end(u)
        while len(_seen_urls) > MAX_SEEN_URLS:
            _seen_urls.popitem(last=False)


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
    _remember([r["url"] for r in rows])
    return (json.dumps(rows, ensure_ascii=False), False) if rows else ("검색 결과가 없습니다.", False)


def extract(url: str) -> tuple[str, bool]:
    """web_search가 돌려준 URL의 본문. (tool_result 문자열, is_error)"""
    url = (url or "").strip()
    if not url:
        return "주소(url)가 비어 있습니다.", True
    if not available():
        return "웹페이지를 읽을 수 없습니다: TAVILY_API_KEY가 설정되지 않았습니다.", True
    with _seen_lock:
        allowed = url in _seen_urls
    if not allowed:
        return "web_search 결과에 나온 URL만 읽을 수 있습니다. 먼저 web_search로 검색하세요.", True
    try:
        res = _tavily().extract(urls=url, format="text", timeout=EXTRACT_TIMEOUT)
    except Exception as e:
        return f"본문 읽기 실패: {type(e).__name__}", True
    rows = res.get("results") or []
    text = ((rows[0].get("raw_content") or "") if rows else "").strip()
    if not text:
        return "본문을 가져오지 못했습니다.", True
    return json.dumps({"url": url, "content": text[:EXTRACT_CHARS], "truncated": len(text) > EXTRACT_CHARS},
                      ensure_ascii=False), False
