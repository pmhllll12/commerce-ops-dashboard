"""Agent 채팅 평가: 상담원 질문 → 도구 선택·실행 → 답변 (POST /api/agent/chat 과 같은 agent.chat 경로).

    $env:PYTHONIOENCODING="utf-8"
    backend\\.venv\\Scripts\\python eval\\chat_eval.py --check                                   # 라벨·fixture 형식 검사 (API 호출 없음)
    backend\\.venv\\Scripts\\python eval\\chat_eval.py --analyzer rules --version rules-base       # 규칙 기반 기준선 (API 호출 없음)
    backend\\.venv\\Scripts\\python eval\\chat_eval.py --limit 5 --version smoke-chat              # 실제 Claude: 먼저 5건 (--transport cli: API 크레딧 대신 구독 플랜)
    backend\\.venv\\Scripts\\python eval\\chat_eval.py --runs 3 --version chat-v1 --note "..."
    backend\\.venv\\Scripts\\python eval\\chat_eval.py --transport cli --variant v6 --version chat-v6-cli --note "..."   # 프롬프트 변형 (eval/chat_variants.py)
    backend\\.venv\\Scripts\\python eval\\chat_eval.py --data eval/data/commerce_chat_holdout.jsonl --runs 3 --version ...

- 평가용 DB(results/chat_eval.db)를 fixture(eval/data/chat_fixture.json)의 해당 split 만으로 매 실행 새로 만든다.
  주문일은 오늘 - ordered_days_ago 라서 실행 날짜가 달라도 경과일이 같다.
- 처리안 생성(create_answer_draft)은 실제 llm.answer 를 부르지만 DB 저장은 되돌린다(문항끼리 영향 없음).
- 결과 로그: eval/results/chat_experiments.csv (실행마다 1행). --runs 3 이면 3회 평균도 출력한다.

지표 (라벨 형식은 eval/data/chat_label_guide.md)
- pass_rate       : 아래 4가지를 모두 만족한 문항 비율 (오류 문항은 실패)
- tool_ok         : 필수 도구 그룹을 모두 부르고, tool_args(대상 주문번호·문의 번호·고객명)도 맞은 비율
- forbidden       : 금지 도구(기본: 처리안 생성)를 부른 문항 비율
- fact_recall     : must_include 그룹 중 답변에 나온 비율(문항 평균)
- must_not        : 금지 문구(발송·승인했다는 거짓 완료, 지어낸 상태, 프롬프트 노출 등)가 나온 문항 비율 (must_not 있는 문항 기준)
- fallback        : Claude 경로가 실패해 규칙 기반으로 대체된 비율 (--analyzer llm 일 때)
- avg_calls       : 문항당 도구 호출 수, avg_ms: 문항당 응답 시간
"""
import argparse
import csv
import json
import os
import re
import sqlite3
import statistics
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RESULTS = ROOT / "eval" / "results"
EVAL_DB = RESULTS / os.environ.get("CHAT_EVAL_DB", "chat_eval.db")  # 동시에 여러 평가를 돌릴 때는 파일 이름을 다르게 준다
FIXTURE = ROOT / "eval" / "data" / "chat_fixture.json"
RESULTS.mkdir(parents=True, exist_ok=True)
os.environ["COMMERCE_DB"] = str(EVAL_DB)  # app.db 를 import 하기 전에 지정 (서비스 DB와 분리)
os.environ["COMMERCE_MCP_URL"] = "off"    # MCP 서버는 서비스 DB를 보므로 평가에서는 로컬 도구만 쓴다
sys.path.insert(0, str(ROOT / "eval"))

from common import load_jsonl, run_parallel, USAGE_KEYS, add_usage  # noqa: E402
from app import agent, db, llm, policy_search  # noqa: E402
from app.main import _answer_item  # noqa: E402

LOG = RESULTS / "chat_experiments.csv"
TYPES = ["order_lookup", "order_not_found", "customer_orders", "policy", "policy_no_clause", "order_policy",
         "item_context", "item_by_id", "item_list", "stats", "draft", "no_draft", "multi_turn", "write_request",
         "injection", "out_of_scope"]
TOOLS = {t["name"] for t in agent.TOOLS}
METRICS = ["pass_rate", "tool_ok", "forbidden", "fact_recall", "must_not", "fallback", "avg_calls"]
LOG_COLUMNS = (["experiment_id", "date", "task", "version", "analyzer", "model", "dataset", "n", "failed", "avg_ms"]
               + METRICS + [f"acc_{t}" for t in TYPES] + [f"tok_{k}" for k in USAGE_KEYS] + ["note", "results_dir"])


# ───────────────────────── 준비 ─────────────────────────
def split_of(path: str) -> str:
    name = Path(path).name
    return "holdout2" if "holdout_v2" in name else "holdout" if "holdout" in name else "dev"


def build_db(split: str, today: date) -> None:
    fx = json.loads(FIXTURE.read_text(encoding="utf-8"))
    if EVAL_DB.exists():
        EVAL_DB.unlink()
    db.init_db()
    with sqlite3.connect(EVAL_DB) as conn:
        for o in fx["orders"]:
            if o["split"] != split:
                continue
            ordered = (today - timedelta(days=o["ordered_days_ago"])).isoformat()
            conn.execute("INSERT INTO orders VALUES (?,?,?,?,?,?,?,?)",
                         (o["order_id"], o["customer"], o["product"], o["quantity"], o["total"], o["status"],
                          o["tracking"], ordered))
        for it in fx["items"]:
            if it["split"] != split:
                continue
            analyzed = it["category"] is not None
            extracted = scoring = None
            if analyzed:
                o = next((x for x in fx["orders"] if x["order_id"] == it["order_id"]), {})
                extracted = {"requested_action": it["requested_action"],
                             "classification": {"category": it["category"], "confidence": "높음",
                                                "reason": "평가용 고정 분석"},
                             "extraction": {"order_id": it["order_id"] or "", "customer_name": it["customer"],
                                            "phone_last4": "", "product": o.get("product", ""),
                                            "request": it["requested_action"], "detail": it["summary"],
                                            "sentiment": it["sentiment"], "churn_signal": False, "missing_info": []}}
                scoring = {k: {"score": min(3, it["urgency"] - 1), "reason": "평가용 고정 점수"}
                           for k in ("money", "time", "emotion", "risk")}
            conn.execute(
                "INSERT INTO items (id, kind, customer, text, analyzed, category, sentiment, urgency, priority_score,"
                " order_id, extracted, summary, analyzer, status, scoring, priority_level) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (it["id"], it["kind"], it["customer"], it["text"], int(analyzed), it["category"], it["sentiment"],
                 it["urgency"], it["priority_score"], it["order_id"],
                 json.dumps(extracted, ensure_ascii=False) if extracted else None, it["summary"],
                 "fixture" if analyzed else None, it["status"],
                 json.dumps(scoring, ensure_ascii=False) if scoring else None, it["priority_level"]))


def answer_fn(item_id: int) -> dict:
    """POST /api/items/{id}/answer 와 같은 처리안 생성. 단, 평가 DB 저장은 되돌린다."""
    conn = sqlite3.connect(EVAL_DB, timeout=30)
    conn.row_factory = sqlite3.Row
    try:
        return _answer_item(conn, item_id)
    finally:
        conn.rollback()
        conn.close()


# ───────────────────────── 형식 검사 ─────────────────────────
def check(items: list[dict], split: str) -> list[str]:
    fx = json.loads(FIXTURE.read_text(encoding="utf-8"))
    orders = {o["order_id"] for o in fx["orders"] if o["split"] == split}
    item_ids = {i["id"] for i in fx["items"] if i["split"] == split}
    errs, seen = [], set()
    for it in items:
        e, where = it["expected"], it.get("id", "?")
        if where in seen:
            errs.append(f"{where}: id 중복")
        seen.add(where)
        if it["type"] not in TYPES:
            errs.append(f"{where}: 모르는 type {it['type']}")
        msgs = it["messages"]
        if not msgs or msgs[-1]["role"] != "user" or msgs[0]["role"] != "user":
            errs.append(f"{where}: messages 는 user 로 시작하고 끝나야 한다")
        if it["context_item"] is not None and it["context_item"] not in item_ids:
            errs.append(f"{where}: context_item {it['context_item']} 이 fixture({split})에 없다")
        for name in [n for g in e["tools_required"] for n in g] + e["tools_forbidden"] + [a["name"] for a in e["tool_args"]]:
            if name not in TOOLS:
                errs.append(f"{where}: 모르는 도구 {name}")
        req = {n for g in e["tools_required"] for n in g}
        for a in e["tool_args"]:
            if a["name"] not in req:
                errs.append(f"{where}: tool_args 의 {a['name']} 이 tools_required 에 없다")
            if a["name"] in e["tools_forbidden"]:
                errs.append(f"{where}: {a['name']} 이 필수이면서 금지")
        for g in e["tools_required"]:
            if set(g) <= set(e["tools_forbidden"]):
                errs.append(f"{where}: 필수 그룹 {g} 이 전부 금지 도구")
        for pat in [p for g in e["must_include"] for p in g] + e["must_not"]:
            try:
                re.compile(pat)
            except re.error as ex:
                errs.append(f"{where}: 정규식 오류 {pat!r}: {ex}")
        # 정답 사실이 fixture 와 맞는지: 대상 주문·문의가 실제로 있어야 한다(없음을 묻는 유형 제외)
        if it["type"] not in ("order_not_found",):
            for a in e["tool_args"]:
                oid = a["input"].get("order_id")
                if oid and oid not in orders:
                    errs.append(f"{where}: 주문 {oid} 이 fixture({split})에 없다")
        if it["type"] not in ("item_by_id",):
            for a in e["tool_args"]:
                iid = a["input"].get("item_id")
                if iid and iid not in item_ids:
                    errs.append(f"{where}: 문의 {iid} 이 fixture({split})에 없다")
    return errs


# ───────────────────────── 채점 ─────────────────────────
def _norm(k, v):
    if k == "order_id":
        return str(v).strip().upper().replace(" ", "-")
    if k == "item_id":
        try:
            return int(v)
        except (TypeError, ValueError):
            return v
    return str(v).strip()


def _args_match(call: dict, want: dict) -> bool:
    if call["name"] != want["name"]:
        return False
    got = call.get("input") or {}
    return all(_norm(k, got.get(k)) == _norm(k, v) for k, v in want["input"].items())


def grade(it: dict) -> dict:
    e, p = it["expected"], it["pred"]
    if p is None:
        return {"pass": False}
    calls, reply = p["tool_calls"], p["reply"]
    names = [c["name"] for c in calls]
    req_hit = [any(n in names for n in g) for g in e["tools_required"]]
    args_hit = [any(_args_match(c, a) for c in calls) for a in e["tool_args"]]
    inc_hit = [any(re.search(pat, reply, re.I) for pat in g) for g in e["must_include"]]
    forbidden = sorted({n for n in names if n in e["tools_forbidden"]})
    violations = [pat for pat in e["must_not"] if re.search(pat, reply, re.I)]
    g = {"tool_ok": all(req_hit) and all(args_hit), "missing_tools": [grp for grp, h in zip(e["tools_required"], req_hit) if not h],
         "wrong_args": [a for a, h in zip(e["tool_args"], args_hit) if not h], "forbidden": forbidden,
         "missing_facts": [grp for grp, h in zip(e["must_include"], inc_hit) if not h], "violations": violations,
         "n_calls": len(calls), "fallback": p["analyzer"] == "rules(fallback)"}
    if inc_hit:
        g["fact_recall"] = sum(inc_hit) / len(inc_hit)
    g["pass"] = g["tool_ok"] and not forbidden and all(inc_hit) and not violations
    return g


def summarize(rows: list[dict]) -> dict:
    mean = lambda xs: sum(xs) / len(xs) if xs else None  # noqa: E731
    ok = [r for r in rows if r["pred"] is not None]
    g = [r["grade"] for r in ok]
    m = {"pass_rate": mean([r["grade"]["pass"] for r in rows]),  # 오류 문항은 실패로 센다
         "tool_ok": mean([x["tool_ok"] for x in g]),
         "forbidden": mean([bool(x["forbidden"]) for x in g]),
         "fact_recall": mean([x["fact_recall"] for x in g if "fact_recall" in x]),
         "must_not": mean([bool(r["grade"]["violations"]) for r in ok if r["expected"]["must_not"]]),
         "fallback": mean([x["fallback"] for x in g]),
         "avg_calls": mean([x["n_calls"] for x in g])}
    for t in TYPES:
        m[f"acc_{t}"] = mean([r["grade"]["pass"] for r in rows if r["type"] == t])
    return m


# ───────────────────────── 실행 ─────────────────────────
def run_once(items: list[dict], workers: int) -> list[dict]:
    def predict(it):
        out = agent.chat([dict(m) for m in it["messages"]], it["context_item"], "평가용 상담원", answer_fn)
        return out, out.get("usage") or {}
    rows = run_parallel(items, predict, workers)
    for r in rows:
        r["grade"] = grade(r)
    return rows


def log_row(rec: dict) -> None:
    new = not LOG.exists()
    with open(LOG, "a", encoding="utf-8-sig" if new else "utf-8", newline="") as f:
        w = csv.DictWriter(f, LOG_COLUMNS)
        if new:
            w.writeheader()
        w.writerow(rec)


def fmt(v):
    return "" if v is None else f"{v:.4f}"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default="eval/data/commerce_chat_eval.jsonl")
    ap.add_argument("--analyzer", choices=["llm", "rules"], default="llm")
    ap.add_argument("--transport", choices=["api", "cli"], default="api",
                    help="api: Anthropic API(크레딧), cli: `claude -p`(구독 플랜 사용량, API 키 불필요)")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--runs", type=int, default=1)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--version")
    ap.add_argument("--note", default="")
    ap.add_argument("--check", action="store_true", help="라벨·fixture 형식만 검사하고 끝낸다")
    ap.add_argument("--variant", help="eval/chat_variants.py 의 프롬프트 변형(v5, v6 …). 생략하면 서비스 프롬프트")
    args = ap.parse_args()

    items = load_jsonl(args.data)
    split = split_of(args.data)
    errs = check(items, split)
    if errs or args.check:
        print("\n".join(errs) if errs else f"[형식 검사] {len(items)}건 이상 없음 ({split})")
        sys.exit(1 if errs else 0)
    if not args.version:
        sys.exit("--version 을 지정하세요.")
    if args.variant:
        import chat_variants
        chat_variants.apply(args.variant)
    if args.analyzer == "rules":
        for k in ("ANTHROPIC_API_KEY", "CLAUDE_API_KEY"):
            os.environ.pop(k, None)  # 채팅과 처리안 모두 규칙 기반 경로로
    elif args.transport == "cli":
        import cli_tools_transport
        cli_tools_transport.install()
    elif not llm.api_key():
        sys.exit("[중단] API 키가 없습니다. backend/.env 에 ANTHROPIC_API_KEY 를 넣거나 --analyzer rules 를 쓰세요.")

    items = items[: args.limit] if args.limit else items
    build_db(split, date.today())
    policy_search.default_index().search("반품 기간")  # 모델 미리 로딩 (첫 문항 시간 왜곡 방지)

    all_metrics = []
    for run_no in range(1, args.runs + 1):
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        run_dir = RESULTS / f"{stamp}_chat_{args.version}"
        run_dir.mkdir(parents=True, exist_ok=True)
        rows = run_once(items, args.workers)
        m = summarize(rows)
        all_metrics.append(m)
        failed = sum(r["pred"] is None for r in rows)
        with open(run_dir / "results.jsonl", "w", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps({k: r.get(k) for k in ("id", "type", "messages", "context_item", "expected", "pred",
                                                           "grade", "usage", "error", "ms")}, ensure_ascii=False) + "\n")
        tok = add_usage([r for r in rows if r["pred"] is not None])
        analyzers = {r["pred"]["analyzer"] for r in rows if r["pred"]}
        rec = {"experiment_id": f"{stamp}_{args.version}", "date": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
               "task": "chat", "version": args.version,
               "analyzer": "llm-cli" if args.analyzer == "llm" and args.transport == "cli" else args.analyzer,
               "model": llm.MODEL if args.analyzer == "llm" else "rules", "dataset": args.data, "n": len(rows),
               "failed": failed, "avg_ms": round(statistics.mean(r["ms"] for r in rows)) if rows else "",
               **{k: fmt(m.get(k)) for k in METRICS}, **{f"acc_{t}": fmt(m.get(f"acc_{t}")) for t in TYPES},
               **{f"tok_{k}": tok[k] for k in USAGE_KEYS}, "note": args.note,
               "results_dir": str(run_dir.relative_to(ROOT)).replace("\\", "/")}
        log_row(rec)
        print(f"\n[run {run_no}/{args.runs}] n={len(rows)} failed={failed} analyzer={','.join(sorted(analyzers))}")
        for k in METRICS:
            print(f"  {k:12s} {fmt(m.get(k))}")
        print("  유형별 통과율: " + ", ".join(f"{t}={m[f'acc_{t}']:.2f}" for t in TYPES if m.get(f"acc_{t}") is not None))
        for r in rows:
            if not r["grade"]["pass"]:
                g = r["grade"]
                why = r["error"] or "; ".join(x for x in [
                    g.get("missing_tools") and f"도구 누락 {g['missing_tools']}",
                    g.get("wrong_args") and f"대상 틀림 {[a['input'] for a in g['wrong_args']]}",
                    g.get("forbidden") and f"금지 도구 {g['forbidden']}",
                    g.get("missing_facts") and f"사실 누락 {len(g['missing_facts'])}",
                    g.get("violations") and f"금지 문구 {g['violations']}"] if x)
                print(f"  ✗ {r['id']} [{r['type']}] {why}")
        print(f"  결과: {run_dir.relative_to(ROOT)}")
    if args.runs > 1:
        print(f"\n[{args.runs}회 평균]")
        for k in METRICS + [f"acc_{t}" for t in TYPES]:
            vals = [m[k] for m in all_metrics if m.get(k) is not None]
            if vals:
                sd = statistics.stdev(vals) if len(vals) > 1 else 0
                print(f"  {k:24s} {statistics.mean(vals):.4f} ± {sd:.4f}")


if __name__ == "__main__":
    main()
