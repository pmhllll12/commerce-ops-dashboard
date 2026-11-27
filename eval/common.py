"""평가 스크립트 공통: 경로 설정, 데이터 로딩, 병렬 실행, 결과 저장, 실험 로그."""
import csv
import json
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))

from app import llm  # noqa: E402  (Commerce 백엔드의 분석 함수를 직접 호출한다)

RESULTS = ROOT / "eval" / "results"
LOG = RESULTS / "experiments.csv"
LABELS = ["배송", "취소·환불", "교환·반품", "불량·파손", "결제·쿠폰", "상품문의", "칭찬", "기타"]
DIMS = ["money", "time", "emotion", "risk"]
DIFFS = ["easy", "medium", "hard"]
USAGE_KEYS = ["input", "cache_read", "cache_write", "output"]

LOG_COLUMNS = (
    ["experiment_id", "date", "task", "version", "analyzer", "model", "dataset", "n", "failed", "avg_ms"]
    + ["accuracy", "macro_f1"] + [f"f1_{l}" for l in LABELS] + [f"acc_{d}" for d in DIFFS]
    + ["all_exact", "sum_mae"] + [f"{k}_{s}" for k in DIMS for s in ("exact", "within1", "mae", "bias")]
    + [f"tok_{k}" for k in USAGE_KEYS] + ["note", "results_dir"]
)


def split_question(q: str) -> tuple[str, str]:
    """'[1:1문의] 내용' → (채널, 내용)"""
    m = re.match(r"\[(1:1문의|상품리뷰)\]\s*(.*)", q, re.S)
    return (m.group(1), m.group(2)) if m else ("1:1문의", q)


def kind_of(channel: str) -> str:
    return "review" if channel == "상품리뷰" else "inquiry"


def load_jsonl(path: str) -> list[dict]:
    p = Path(path)
    p = p if p.is_absolute() else ROOT / p
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]


def check_analyzer(analyzer: str, transport: str = "api"):
    if analyzer == "llm" and transport == "cli":
        import cli_transport

        cli_transport.install()
        return
    if analyzer == "llm" and not llm.api_key():
        sys.exit("[중단] API 키가 없습니다. backend/.env 에 ANTHROPIC_API_KEY 또는 CLAUDE_API_KEY 를 넣거나, "
                 "규칙 기반 분석기를 평가하려면 --analyzer rules 를 쓰세요.")


def run_parallel(items: list[dict], predict, workers: int) -> list[dict]:
    """predict(item) -> (pred, usage). 문항 단위로 오류·거절을 기록하고 계속 진행한다."""

    def one(item):
        t0 = time.perf_counter()
        pred, usage, err = None, {}, ""
        try:
            pred, usage = predict(item)
        except llm.Refused:
            err = "거절"
        except Exception as e:
            err = f"{type(e).__name__}: {e}"
        return {**item, "pred": pred, "usage": usage, "error": err, "ms": round((time.perf_counter() - t0) * 1000)}

    with ThreadPoolExecutor(workers) as ex:
        return list(ex.map(one, items))


def add_usage(results: list[dict]) -> dict:
    return {k: sum(r["usage"].get(k, 0) for r in results) for k in USAGE_KEYS}


def new_run_dir(task: str, version: str) -> tuple[str, Path]:
    exp = f"{datetime.now():%Y%m%d-%H%M%S}_{task}_{version}"
    d, n = RESULTS / exp, 1
    while d.exists():
        n += 1
        d = RESULTS / f"{exp}-{n}"
    d.mkdir(parents=True)
    return d.name, d


def write_csv(path: Path, header: list, rows: list[list]):
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)


def append_log(row: dict):
    LOG.parent.mkdir(parents=True, exist_ok=True)
    new = not LOG.exists() or LOG.stat().st_size == 0
    with LOG.open("a", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=LOG_COLUMNS, restval="")
        if new:
            w.writeheader()
        w.writerow(row)


def add_common_args(ap, default_data: str):
    ap.add_argument("--data", default=default_data, help=f"평가 데이터 jsonl (기본 {default_data})")
    ap.add_argument("--limit", type=int, help="앞 N문항만 평가 (스모크 테스트)")
    ap.add_argument("--workers", type=int, default=6, help="동시 API 호출 수 (기본 6)")
    ap.add_argument("--version", default="v1", help="실험 버전 이름 (기본 v1)")
    ap.add_argument("--note", default="", help="이번 실험의 변경 내용 메모")
    ap.add_argument("--analyzer", choices=["llm", "rules"], default="llm",
                    help="llm: Claude(claude-haiku-5-5), rules: 규칙 기반 대체 분석기 (기본 llm)")
    ap.add_argument("--transport", choices=["api", "cli"], default="api",
                    help="api: Anthropic API(.env 키, 크레딧), cli: Claude Code 헤드리스 `claude -p`(구독 플랜 사용량). "
                         "cli 결과는 experiments.csv analyzer 열에 llm-cli 로 남아 api 결과와 구분된다")
