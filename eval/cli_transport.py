"""평가 전용: Claude API 대신 Claude Code 헤드리스 모드(`claude -p`)로 호출해 구독 플랜 사용량을 쓴다.

`--transport cli` 를 주면 llm._json_call 을 아래 cli_json_call 로 바꿔 끼운다. 서비스(backend) 코드는 그대로다.
- 모델은 llm.MODEL(claude-haiku-5-5) 고정, effort·system 프롬프트·JSON 스키마(--json-schema)는 API 경로와 같은 값을 넘긴다.
- 도구·설정 파일·슬래시 명령·MCP를 모두 끄고, 프로젝트 CLAUDE.md 가 읽히지 않게 빈 작업 폴더에서 실행한다.
- 자식 프로세스 환경에서 ANTHROPIC_API_KEY / CLAUDE_API_KEY 를 지워 API 크레딧이 아니라 claude.ai 로그인으로 인증되게 한다.

주의: API 경로와 완전히 같은 조건은 아니다(구조화 출력이 도구 호출로 구현되고 Claude Code 가 붙이는 시스템 문맥이 있음).
그래서 cli 결과는 cli 결과끼리만 비교한다 (experiments.csv 의 analyzer 열이 llm-cli).
"""
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from app import llm

_WORKDIR = Path(tempfile.gettempdir()) / "commerce_eval_cli"
_TIMEOUT_S = 180


def _env() -> dict:
    env = dict(os.environ)
    for k in ("ANTHROPIC_API_KEY", "CLAUDE_API_KEY", "ANTHROPIC_AUTH_TOKEN"):
        env.pop(k, None)
    return env


def _claude() -> str:
    exe = shutil.which("claude")
    if not exe:
        raise RuntimeError("claude CLI 를 찾을 수 없습니다 (Claude Code 설치·로그인 필요)")
    return exe


def cli_json_call(prompt: str, schema: dict, user: str, effort: str = "low") -> tuple[dict, dict]:
    _WORKDIR.mkdir(exist_ok=True)
    cmd = [_claude(), "-p", "--model", llm.MODEL, "--effort", effort,
           "--system-prompt", prompt, "--json-schema", json.dumps(schema, ensure_ascii=False),
           "--tools", "", "--setting-sources", "", "--disable-slash-commands", "--strict-mcp-config",
           "--no-session-persistence", "--output-format", "json"]
    proc = subprocess.run(cmd, input=user, capture_output=True, text=True, encoding="utf-8",
                          cwd=_WORKDIR, env=_env(), timeout=_TIMEOUT_S)
    try:
        out = json.loads(proc.stdout)
    except json.JSONDecodeError:
        raise RuntimeError(f"claude -p 출력 해석 실패 (exit {proc.returncode}): "
                           f"{(proc.stderr or proc.stdout).strip()[:300]}")
    if out.get("is_error") or out.get("subtype") != "success":
        raise RuntimeError(f"claude -p 오류: {out.get('subtype')} {str(out.get('result', ''))[:300]}")
    if out.get("stop_reason") == "refusal":
        raise llm.Refused("모델이 요청을 거절했습니다.")
    data = out.get("structured_output")
    if not isinstance(data, dict):
        raise RuntimeError(f"구조화 출력 없음: {str(out.get('result', ''))[:300]}")
    u = out.get("usage", {})
    usage = {"input": u.get("input_tokens", 0), "cache_read": u.get("cache_read_input_tokens", 0),
             "cache_write": u.get("cache_creation_input_tokens", 0), "output": u.get("output_tokens", 0)}
    return data, usage


def install():
    llm._json_call = cli_json_call
