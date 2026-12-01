"""정책 검색 평가: vector / bm25 / hybrid / rerank 비교, "조항 없음" 임계값 탐색.

    $env:PYTHONIOENCODING="utf-8"
    backend\\.venv\\Scripts\\python eval\\policy_retrieval_eval.py --limit 5 --version smoke
    backend\\.venv\\Scripts\\python eval\\policy_retrieval_eval.py --chunks para --version r1 --note "..." --sweep
    backend\\.venv\\Scripts\\python eval\\policy_retrieval_eval.py --data eval/data/policy_retrieval_holdout.jsonl \\
        --th rerank=-5.0 --version r1-holdout

검색은 LLM을 쓰지 않아 결정적이므로 조건마다 1회 실행한다(3회 평균 불필요).

지표(정답 조항이 있는 문항)
- hit1: Top-1이 정답 조항 중 하나
- recall3: Top-3 안에 정답 조항이 하나라도 있음
- all3: all_gold 문항에서 정답 조항이 Top-3에 모두 있음
- mrr: 정답 조항의 첫 순위 역수(Top-10)
"조항 없음" 판정(임계값 th: Top-1 점수 < th 이면 "관련 조항 없음")
- none_acc: 정답이 없는 문항을 "없음"으로 돌려준 비율
- reject_rate: 정답이 있는 문항을 "없음"으로 잘못 돌려준 비율
- end_acc: 전체 문항 기준 최종 정답률 (없음 문항은 없음, 있는 문항은 없음이 아니고 Top-3 적중)
"""
import argparse
import csv
import json
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))

from app import policy_search as ps  # noqa: E402
from app.policy_index import POLICY_DIR, build  # noqa: E402

RESULTS = ROOT / "eval" / "results"
LOG = RESULTS / "policy_experiments.csv"
TYPES = ["keyword", "customer", "confusable", "multi", "none", "injection"]
METRICS = ["hit1", "recall3", "all3", "mrr", "none_acc", "reject_rate", "end_acc"]
LOG_COLUMNS = (["experiment_id", "date", "task", "version", "method", "chunks", "tokenizer", "embed", "reranker", "dataset", "n", "threshold",
                "avg_ms"] + METRICS + [f"recall3_{t}" for t in TYPES if t != "none"] + ["note", "results_dir"])


def load(path: str) -> list[dict]:
    p = Path(path)
    p = p if p.is_absolute() else ROOT / p
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]


def matches(retrieved: str, gold: str) -> bool:
    """조 단위 청크(P05)는 그 조의 모든 항(P05-2)을 포함한 것으로 본다."""
    return retrieved == gold or ("-" not in retrieved and gold.startswith(retrieved + "-"))


def first_rank(ids: list[str], golds: list[str]):
    for i, r in enumerate(ids, 1):
        if any(matches(r, g) for g in golds):
            return i
    return None


def score_items(rows: list[dict], th) -> dict:
    """rows: [{gold, all_gold, type, ids(Top-10), top1}] → 지표"""
    ans = [r for r in rows if r["gold"]]
    none = [r for r in rows if not r["gold"]]
    rej = lambda r: th is not None and r["top1"] < th  # noqa: E731
    out = {}
    for r in rows:
        rk = first_rank(r["ids"], r["gold"]) if r["gold"] else None
        r["rank"] = rk
        r["rejected"] = rej(r)
        r["hit3"] = rk is not None and rk <= 3
        r["all_hit3"] = all(any(matches(x, g) for x in r["ids"][:3]) for g in r["gold"]) if r["gold"] else None
        r["correct"] = r["rejected"] if not r["gold"] else (not r["rejected"] and r["hit3"])
    if ans:
        out["hit1"] = sum(r["rank"] == 1 for r in ans) / len(ans)
        out["recall3"] = sum(r["hit3"] for r in ans) / len(ans)
        multi = [r for r in ans if r.get("all_gold")]
        out["all3"] = sum(r["all_hit3"] for r in multi) / len(multi) if multi else None
        out["mrr"] = sum(1 / r["rank"] for r in ans if r["rank"]) / len(ans)
        out["reject_rate"] = sum(r["rejected"] for r in ans) / len(ans)
    out["none_acc"] = sum(r["rejected"] for r in none) / len(none) if none else None
    out["end_acc"] = sum(r["correct"] for r in rows) / len(rows)
    for t in TYPES:
        sub = [r for r in ans if r["type"] == t]
        if sub:
            out[f"recall3_{t}"] = sum(r["hit3"] for r in sub) / len(sub)
    return out


def sweep(rows: list[dict]):
    """end_acc가 가장 높은 임계값(동점이면 정답 있는 문항 거절이 적은 쪽 = 낮은 값)."""
    cands = sorted({r["top1"] for r in rows})
    best = (score_items(rows, None)["end_acc"], None)
    for i, c in enumerate(cands):
        th = (c + cands[i + 1]) / 2 if i + 1 < len(cands) else c + 1e-6  # 두 점수 사이 중간값
        acc = score_items(rows, th)["end_acc"]
        if acc > best[0] + 1e-12:
            best = (acc, round(th, 4))
    return best[1]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default="eval/data/policy_retrieval_eval.jsonl")
    ap.add_argument("--methods", default=",".join(ps.METHODS))
    ap.add_argument("--chunks", choices=["para", "article"], default="para")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--embed", default=ps.EMBED_MODEL)
    ap.add_argument("--reranker", default=ps.RERANKER_MODEL)
    ap.add_argument("--candidates", type=int, default=ps.RERANK_CANDIDATES, help="리랭커에 넣을 hybrid 후보 수")
    ap.add_argument("--th", action="append", default=[], help="method=값 고정 임계값 (holdout용)")
    ap.add_argument("--sweep", action="store_true", help="이 데이터에서 end_acc 최고 임계값 탐색 (dev 전용)")
    ap.add_argument("--version", required=True)
    ap.add_argument("--note", default="")
    args = ap.parse_args()

    items = load(args.data)[: args.limit] if args.limit else load(args.data)
    chunks_path = POLICY_DIR / ("policy_chunks.jsonl" if args.chunks == "para" else "policy_chunks_article.jsonl")
    build(args.chunks, chunks_path)
    index = ps.PolicyIndex(chunks_path, args.embed, args.reranker)
    fixed = {k: float(v) for k, v in (s.split("=") for s in args.th)}
    tok = ps.tokenizer_name()

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    run_dir = RESULTS / f"{stamp}_policy_{args.version}"
    run_dir.mkdir(parents=True, exist_ok=True)
    new_log = not LOG.exists()
    summary = []
    for method in args.methods.split(","):
        rows, t0 = [], time.perf_counter()
        for it in items:
            hits = index.rerank(it["query"], 10, args.candidates) if method == "rerank"                 else index.search(it["query"], method, 10)
            rows.append({**it, "ids": [h["clause_id"] for h in hits], "scores": [h["score"] for h in hits],
                         "top1": hits[0]["score"] if hits else float("-inf")})
        avg_ms = round((time.perf_counter() - t0) * 1000 / max(len(items), 1))
        th = fixed.get(method)
        if args.sweep:
            th = sweep(rows)
        m = score_items(rows, th)
        exp_id = f"{stamp}_{args.version}_{method}"
        with open(run_dir / f"{method}.jsonl", "w", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps({k: r[k] for k in ("id", "type", "query", "gold", "ids", "scores", "rank",
                                                       "rejected", "correct")}, ensure_ascii=False) + "\n")
        rec = {"experiment_id": exp_id, "date": datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "task": "policy_retrieval",
               "version": args.version, "method": method, "chunks": args.chunks, "tokenizer": tok,
               "embed": args.embed.split("/")[-1], "reranker": args.reranker.split("/")[-1] if method == "rerank" else "",
               "dataset": args.data, "n": len(items), "threshold": "" if th is None else th, "avg_ms": avg_ms,
               **{k: "" if m.get(k) is None else f"{m[k]:.4f}" for k in LOG_COLUMNS if k in m},
               "note": args.note, "results_dir": str(run_dir.relative_to(ROOT)).replace("\\", "/")}
        with open(LOG, "a", encoding="utf-8-sig" if new_log else "utf-8", newline="") as f:
            w = csv.DictWriter(f, LOG_COLUMNS)
            if new_log:
                w.writeheader()
                new_log = False
            w.writerow(rec)
        summary.append((method, th, avg_ms, m))

    print(f"\n데이터 {args.data} (n={len(items)}), 청크 {args.chunks}, 토크나이저 {tok}")
    hdr = ["method", "th", "ms"] + METRICS + [f"r3_{t[:4]}" for t in TYPES if t != "none"]
    print("  ".join(f"{h:>8s}" for h in hdr))
    for method, th, ms, m in summary:
        vals = [method, "-" if th is None else f"{th:.3f}", str(ms)]
        vals += ["-" if m.get(k) is None else f"{m[k]:.3f}" for k in METRICS]
        vals += ["-" if m.get(f"recall3_{t}") is None else f"{m[f'recall3_{t}']:.3f}" for t in TYPES if t != "none"]
        print("  ".join(f"{v:>8s}" for v in vals))
    print(f"결과: {run_dir}")


if __name__ == "__main__":
    main()
