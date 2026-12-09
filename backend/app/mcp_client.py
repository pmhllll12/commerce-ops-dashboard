"""Agent 채팅이 조회 도구를 MCP 서버(`mcp_server.py`)로 부르는 클라이언트.

- 서버 주소: `COMMERCE_MCP_URL` (기본 http://127.0.0.1:8765/mcp). `off`면 MCP를 쓰지 않는다.
- 서버가 꺼져 있거나 연결이 실패하면 `MCPUnavailable`을 던진다. 호출한 쪽(agent)은 로컬 도구로 대체한다.
- 한 번 실패하면 `RETRY_AFTER`초 동안은 연결을 시도하지 않는다 (꺼진 서버 때문에 매 호출이 느려지지 않게).
"""
import asyncio
import os
import threading
import time

DEFAULT_URL = "http://127.0.0.1:8765/mcp"
TIMEOUT = 30.0          # 정책 검색 첫 호출(모델 로딩)도 버틸 만큼
CONNECT_TIMEOUT = 2.0   # 서버가 꺼져 있을 때 오래 기다리지 않는다
RETRY_AFTER = 30.0

_lock = threading.Lock()
_down_until = 0.0


class MCPUnavailable(Exception):
    """MCP 서버를 쓸 수 없음 (꺼짐·연결 실패·프로토콜 오류). 도구 자체의 실패와는 다르다."""


def server_url() -> str | None:
    url = os.getenv("COMMERCE_MCP_URL", DEFAULT_URL).strip()
    return None if url.lower() in ("", "off", "0", "none") else url


def enabled() -> bool:
    return server_url() is not None


def _mark_down():
    global _down_until
    with _lock:
        _down_until = time.monotonic() + RETRY_AFTER


def _is_down() -> bool:
    with _lock:
        return time.monotonic() < _down_until


async def _call(url: str, name: str, args: dict) -> tuple[str, bool]:
    import httpx2
    from mcp import Client
    from mcp.client.streamable_http import streamable_http_client

    timeout = httpx2.Timeout(TIMEOUT, connect=CONNECT_TIMEOUT)
    async with httpx2.AsyncClient(timeout=timeout) as http:
        async with Client(streamable_http_client(url, http_client=http), read_timeout_seconds=TIMEOUT) as client:
            res = await client.call_tool(name, args)
    text = "\n".join(c.text for c in res.content if getattr(c, "type", None) == "text")
    prefix = f"Error executing tool {name}: "  # SDK가 ToolError 문장 앞에 붙이는 머리말 (로컬 결과와 같게 뗀다)
    if res.is_error and text.startswith(prefix):
        text = text[len(prefix):]
    return text, bool(res.is_error)


def call_tool(name: str, args: dict) -> tuple[str, bool]:
    """MCP 서버의 도구를 부른다. (tool_result 문자열, is_error). 서버를 못 쓰면 MCPUnavailable."""
    url = server_url()
    if url is None:
        raise MCPUnavailable("MCP 사용 안 함 (COMMERCE_MCP_URL=off)")
    if _is_down():
        raise MCPUnavailable("MCP 서버가 최근 응답하지 않음")
    args = {k: v for k, v in args.items() if v is not None}
    try:
        return asyncio.run(_call(url, name, args))
    except Exception as exc:
        _mark_down()
        cause = exc
        while isinstance(cause, BaseExceptionGroup) and cause.exceptions:  # anyio TaskGroup이 감싼 원인을 꺼낸다
            cause = cause.exceptions[0]
        raise MCPUnavailable(f"{type(cause).__name__}: {cause}") from exc
