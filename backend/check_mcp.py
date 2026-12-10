"""LLM 없이 MCP 서버 연결과 도구 호출만 확인한다 (Anthropic API 키 불필요, FDE 실습 05의 check_mcp.py).

실행 (backend 폴더에서, 다른 터미널에 `python -m app.mcp_server`가 켜져 있어야 함):
    .venv\\Scripts\\python check_mcp.py
    .venv\\Scripts\\python check_mcp.py --web                                   # web_search·web_extract(Tavily)도 호출
    .venv\\Scripts\\python check_mcp.py --url http://127.0.0.1:8766/mcp

- 서버의 도구 목록을 받아 출력하고, 조회 도구를 한 번씩 직접 호출한다.
- 없는 주문번호는 MCP 오류 결과(isError)로 돌아와야 정상이다.
"""
import argparse
import asyncio
import json
import os
import sys

DEFAULT_URL = "http://127.0.0.1:8765/mcp"
CHECKS = [
    ("get_order", {"order_id": "ORD-10001"}, False),
    ("find_orders_by_customer", {"customer_name": "김민수"}, False),
    ("list_items", {"limit": 3}, False),
    ("get_stats", {}, False),
    ("search_policy", {"query": "단순변심 반품 기간"}, False),
    ("get_order", {"order_id": "ORD-99999"}, True),  # 없는 주문 → isError 기대
]


def _text(res) -> str:
    return "\n".join(c.text for c in res.content if getattr(c, "type", None) == "text")


async def run(url: str, web: bool) -> bool:
    import httpx2
    from mcp import Client
    from mcp.client.streamable_http import streamable_http_client

    async with httpx2.AsyncClient(timeout=httpx2.Timeout(60.0, connect=3.0)) as http:
        async with Client(streamable_http_client(url, http_client=http), read_timeout_seconds=60.0) as client:
            tools = (await client.list_tools()).tools
            names = [t.name for t in tools]
            print(f"MCP 서버: {url}\n도구 {len(tools)}개")
            for t in tools:
                ro = getattr(t.annotations, "read_only_hint", None) if t.annotations else None
                print(f"- {t.name} (readOnly={ro}): {(t.description or '')[:50]}…")

            checks = list(CHECKS)
            if web:
                if "web_search" in names:
                    checks.append(("web_search", {"query": "CJ대한통운 배송 지연 공지", "max_results": 2}, False))
                    # 검색 결과에 없던 URL은 열지 않아야 정상
                    checks.append(("web_extract", {"url": "https://example.com/?q=not-in-search"}, True))
                else:
                    print("\n[web_search·web_extract] 서버에 없음 → 서버를 띄운 환경에 TAVILY_API_KEY를 넣고 다시 실행하세요.")

            ok = True
            for name, args, expect_error in checks:
                res = await client.call_tool(name, args)
                text = _text(res)
                good = bool(res.is_error) == expect_error
                ok &= good
                flag = ("정상" if good else "확인 필요") + (" (오류 기대)" if expect_error else "")
                if name == "web_search" and good and text.startswith("["):
                    checks.append(("web_extract", {"url": json.loads(text)[0]["url"]}, False))  # 검색 1위 본문 읽기
                print(f"\n[{name}] {args} → {flag}\n  {text[:240]}{' …' if len(text) > 240 else ''}")
    return ok


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default=os.getenv("COMMERCE_MCP_URL") or DEFAULT_URL)
    ap.add_argument("--web", action="store_true", help="web_search·web_extract(Tavily)도 호출 (서버 쪽 TAVILY_API_KEY 필요)")
    a = ap.parse_args()
    try:
        ok = asyncio.run(run(a.url, a.web))
    except Exception as e:
        cause = e
        while isinstance(cause, BaseExceptionGroup) and cause.exceptions:
            cause = cause.exceptions[0]
        print(f"MCP 서버({a.url})에 붙지 못했습니다: {type(cause).__name__}: {cause}")
        print("먼저 다른 터미널에서 `python -m app.mcp_server`를 실행하세요.")
        return 1
    print("\n결과:", "모두 정상" if ok else "확인 필요")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
