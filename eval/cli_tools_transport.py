"""평가 전용: 도구를 쓰는 LLM 경로(Agent 채팅·처리안)를 `claude -p`(구독 플랜 사용량)로 실행한다.

`--transport cli` 를 주면 agent._chat_claude 와 llm._answer_claude 를 바꿔 끼운다. 서비스(backend) 코드는 그대로다.
- 문항마다 127.0.0.1 임시 포트에 MCP 서버를 열어 같은 도구 정의(schema)를 주고, 실행은 이 프로세스 안의 원래 함수가 한다
  (평가 DB를 그대로 보고 도구 호출 기록도 여기서 남긴다).
- 처리안은 API 경로처럼 2단계다: 1) 도구로 조회 2) 같은 세션을 이어 FINALIZE + JSON 스키마(도구 없음).

API 경로와 다른 점 (그래서 cli 결과는 cli 결과끼리만 비교한다):
- 도구 이름에 mcp__commerce__ 가 붙고, Claude Code 가 붙이는 시스템 문맥이 있다.
- 이전 대화(multi_turn)는 메시지가 아니라 <conversation> 블록 글로 넣는다.
- 도구 호출 라운드 한도(6회)는 적용하지 않는다(제한 시간만 있음).
"""
import contextlib
import json
import socket
import subprocess
import threading
import time
import uuid
from pathlib import Path

import anyio
import mcp_types as types
import uvicorn
from mcp.server.lowlevel import Server

import cli_transport as base
from app import agent, llm, shop

_TIMEOUT_S = 300
SERVER = "commerce"


@contextlib.contextmanager
def _tool_server(tools: list[dict], execute):
    """execute(name, args) -> (text, is_error). 도구를 여는 임시 MCP 서버의 주소를 돌려준다."""
    async def on_list(ctx, params):
        return types.ListToolsResult(tools=[
            types.Tool(name=t["name"], description=t["description"], input_schema=t["input_schema"]) for t in tools])

    async def on_call(ctx, params):
        text, err = await anyio.to_thread.run_sync(execute, params.name, dict(params.arguments or {}))
        return types.CallToolResult(content=[types.TextContent(type="text", text=text)], is_error=err)

    app = Server(SERVER, on_list_tools=on_list, on_call_tool=on_call).streamable_http_app(
        stateless_http=True, json_response=True)
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    srv = uvicorn.Server(uvicorn.Config(app, log_level="error"))
    th = threading.Thread(target=srv.run, kwargs={"sockets": [sock]}, daemon=True)
    th.start()
    try:
        deadline = time.monotonic() + 15
        while not srv.started:
            if time.monotonic() > deadline or not th.is_alive():
                raise RuntimeError("평가용 MCP 서버를 띄우지 못했습니다.")
            time.sleep(0.02)
        yield f"http://127.0.0.1:{sock.getsockname()[1]}/mcp"
    finally:
        srv.should_exit = True
        th.join(5)
        sock.close()


def _run(system: str, user: str, effort: str, url: str | None = None, extra: tuple = ()) -> tuple[dict, dict]:
    base._WORKDIR.mkdir(exist_ok=True)
    cmd = [base._claude(), "-p", "--model", llm.MODEL, "--effort", effort, "--system-prompt", system,
           "--tools", "", "--setting-sources", "", "--disable-slash-commands", "--strict-mcp-config",
           "--output-format", "json", *extra]
    if url:
        cmd += ["--mcp-config", json.dumps({"mcpServers": {SERVER: {"type": "http", "url": url}}}),
                "--allowedTools", f"mcp__{SERVER}"]
    env = {**base._env(), "ENABLE_TOOL_SEARCH": "false", "MCP_TOOL_TIMEOUT": "240000"}
    proc = subprocess.run(cmd, input=user, capture_output=True, text=True, encoding="utf-8",
                          cwd=base._WORKDIR, env=env, timeout=_TIMEOUT_S)
    try:
        out = json.loads(proc.stdout)
    except json.JSONDecodeError:
        raise RuntimeError(f"claude -p 출력 해석 실패 (exit {proc.returncode}): {(proc.stderr or proc.stdout).strip()[:300]}")
    if out.get("is_error") or out.get("subtype") != "success":
        raise RuntimeError(f"claude -p 오류: {out.get('subtype')} {str(out.get('result', ''))[:300]}")
    if out.get("stop_reason") == "refusal":
        raise llm.Refused("모델이 요청을 거절했습니다.")
    u = out.get("usage", {})
    return out, {"input": u.get("input_tokens", 0), "cache_read": u.get("cache_read_input_tokens", 0),
                 "cache_write": u.get("cache_creation_input_tokens", 0), "output": u.get("output_tokens", 0)}


def chat_claude(history: list[dict], context: str, answer_fn, changed: set):
    """agent._chat_claude 대체. (답변, 도구 호출 기록, usage)"""
    tools = agent.active_tools()
    prompt = agent.SYSTEM_PROMPT + (agent.WEB_SEARCH_RULE if any(t["name"] == "web_search" for t in tools) else "")
    calls = []

    def execute(name, args):
        text, err, source = agent.execute(name, args, answer_fn, changed)
        calls.append({"round": len(calls) + 1, "name": name, "input": args, "is_error": err, "tool_source": source})
        return text, err

    user = history[-1]["content"]
    if len(history) > 1:
        who = {"user": "상담원", "assistant": "Agent"}
        past = "\n".join(f"{who[m['role']]}: {m['content']}" for m in history[:-1])
        user = f"<conversation>\n{past}\n</conversation>\n\n{user}"
    with _tool_server(tools, execute) as url:
        out, usage = _run(prompt, f"{context}\n\n{user}", "low", url, ("--no-session-persistence",))
    text = str(out.get("result") or "").strip()
    return text or "답을 만들지 못했습니다. 다시 물어봐 주세요.", calls, usage


def answer_claude(block: str, prompt: str = llm.ANSWER_PROMPT, schema: dict = llm.ANSWER_SCHEMA, tools=None):
    """llm._answer_claude 대체. (처리안 JSON, usage, 도구 호출 기록)"""
    tools = shop.TOOLS if tools is None else tools
    calls, sid = [], str(uuid.uuid4())

    def execute(name, args):
        text, err = shop.execute_tool(name, args)
        call = {"round": len(calls) + 1, "name": name, "input": args, "is_error": err}
        if name == "search_policy":
            call["clause_ids"] = llm._clause_ids(text, err)
        calls.append(call)
        return text, err

    try:
        with _tool_server(tools, execute) as url:
            _, u1 = _run(prompt, block, "medium", url, ("--session-id", sid))
        out, u2 = _run(prompt, llm.FINALIZE, "medium", None,
                       ("--resume", sid, "--json-schema", json.dumps(schema, ensure_ascii=False)))
    finally:  # 2단계에 이어 쓰려고 저장한 이 세션 파일만 지운다
        for p in (Path.home() / ".claude" / "projects").glob(f"*/{sid}.jsonl"):
            p.unlink(missing_ok=True)
    data = out.get("structured_output")
    if not isinstance(data, dict):
        raise RuntimeError(f"구조화 출력 없음: {str(out.get('result', ''))[:300]}")
    return data, llm._add_usage(u1, u2), calls


def install():
    base.install()                     # _json_call (심사 등)
    llm.api_key = lambda: "cli"        # 키가 없어도 LLM 경로로 들어가게 (실제 호출에는 쓰이지 않음)
    agent._chat_claude = chat_claude
    llm._answer_claude = answer_claude
