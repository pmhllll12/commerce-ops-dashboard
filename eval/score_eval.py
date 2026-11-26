"""루브릭 채점 평가: 실제 파이프라인과 같이 classify → extract → score 를 거친 점수를 정답과 비교한다.

  python eval/score_eval.py --data eval/data/commerce_score_eval.jsonl --limit 5 --note "스모크"
  python eval/score_eval.py --data eval/data/commerce_score_eval_v2.jsonl --variant B2   # 기법 실험 (eval/score_variants.py)

지표: 4항목 전부 일치율, 항목별 exact / within1 / MAE / bias(예측-정답, +면 과대), 합계(0~12) MAE.
결과: eval/results/<타임스탬프>_score_<version>/predictions.csv + eval/results/experiments.csv 1행 누적.
"""
import argparse
from datetime import datetime

import common as c


def make_predict(analyzer: str):
    def predict(item):
        channel, content = c.split_question(item["question"])
        if analyzer == "rules":
            a = c.llm._rule_based(content, c.kind_of(channel))
            return {k: a.scoring[k]["score"] for k in c.DIMS}, {}
        cls, u1 = c.llm.classify(channel, content)
        ext, u2 = c.llm.extract(channel, content, "", cls["category"])
        sc, u3 = c.llm.score(channel, content, "", cls["category"], ext)
        usage = {k: u1[k] + u2[k] + u3[k] for k in c.USAGE_KEYS}
        return {k: int(sc[k]["score"]) for k in c.DIMS}, usage

    return predict


def agg(rows):
    n = len(rows) or 1
    out = {"n": len(rows)}
    for k in c.DIMS:
        d = [r["pred"][k] - r["gold"][k] for r in rows]
        out[k] = {"exact": sum(x == 0 for x in d) / n, "within1": sum(abs(x) <= 1 for x in d) / n,
                  "mae": sum(abs(x) for x in d) / n, "bias": sum(d) / n}
    out["sum_mae"] = sum(abs(sum(r["pred"].values()) - sum(r["gold"].values())) for r in rows) / n
    out["all_exact"] = sum(all(r["pred"][k] == r["gold"][k] for k in c.DIMS) for r in rows) / n
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    c.add_common_args(ap, "eval/data/commerce_score_eval.jsonl")
    ap.add_argument("--variant", help="eval/score_variants.py 의 변형 이름 (예: B2). 앞 단계는 캐시를 쓴다. "
                                      "생략하면 서비스 파이프라인 classify → extract → score")
    a = ap.parse_args()
    c.check_analyzer(a.analyzer, a.transport)

    items = c.load_jsonl(a.data)[: a.limit]
    predict = make_predict(a.analyzer)
    if a.variant:
        import score_variants as sv

        predict = sv.make_predict(a.variant, sv.upstream_cache(a.data, items, a.workers))
        if a.version == "v1":
            a.version = a.variant
        a.note = a.note or sv.VARIANTS[a.variant][0]
    model = c.llm.MODEL if a.analyzer == "llm" else "rules"
    print(f"{len(items)}문항 채점 평가 ({model}, workers={a.workers}{', ' + a.variant if a.variant else ''})")
    results = c.run_parallel(items, predict, a.workers)
    ok = [r for r in results if r["pred"]]
    m = agg(ok)
    m["failed"] = len(results) - len(ok)
    exp, out = c.new_run_dir("score", a.version)

    c.write_csv(out / "predictions.csv",
                ["id", "difficulty", "question", *[f"gold_{k}" for k in c.DIMS], *[f"pred_{k}" for k in c.DIMS],
                 "diff_total", "note", "ms", "error"],
                [[r["id"], r.get("difficulty", ""), r["question"], *[r["gold"][k] for k in c.DIMS],
                  *[(r["pred"] or {}).get(k, "") for k in c.DIMS],
                  sum(r["pred"].values()) - sum(r["gold"].values()) if r["pred"] else "",
                  r.get("note", ""), r["ms"], r["error"]] for r in results])

    tok = c.add_usage(results)
    ms = [r["ms"] for r in results]
    c.append_log({
        "experiment_id": exp, "date": f"{datetime.now():%Y-%m-%d %H:%M:%S}", "task": "score", "version": a.version,
        "analyzer": "llm-cli" if a.analyzer == "llm" and a.transport == "cli" else a.analyzer, "model": model, "dataset": a.data,
        "n": len(results), "failed": m["failed"], "avg_ms": round(sum(ms) / len(ms)) if ms else "",
        "all_exact": f"{m['all_exact']:.4f}", "sum_mae": f"{m['sum_mae']:.3f}",
        **{f"{k}_{s}": f"{m[k][s]:.4f}" for k in c.DIMS for s in ("exact", "within1", "mae", "bias")},
        **{f"tok_{k}": v for k, v in tok.items()}, "note": a.note, "results_dir": out.relative_to(c.ROOT).as_posix()})

    print(f"\n4항목 모두 일치 {m['all_exact']:.1%} · 합계 MAE {m['sum_mae']:.2f} · 실패 {m['failed']}")
    print("항목      exact  within1   MAE   bias")
    for k in c.DIMS:
        v = m[k]
        print(f"{k:<9}{v['exact']:>6.1%}{v['within1']:>8.1%}{v['mae']:>7.2f}{v['bias']:>+7.2f}")
    by = []
    for d in c.DIFFS:
        g = [r for r in ok if r.get("difficulty") == d]
        if g:
            by.append(f"{d} {agg(g)['all_exact']:.0%}({len(g)})")
    print("난이도별 4항목 일치:", ", ".join(by))
    print(f"토큰: {tok}")
    for r in ok:
        if any(r["pred"][k] != r["gold"][k] for k in c.DIMS):
            print(f"  불일치 {r['id']} [{r.get('difficulty', '')}] "
                  f"{'/'.join(str(r['gold'][k]) for k in c.DIMS)} → {'/'.join(str(r['pred'][k]) for k in c.DIMS)} | {r['question'][:50]}")
    for r in results:
        if r["error"]:
            print(f"  실패 {r['id']}: {r['error']}")
    print(f"\n결과: {out.relative_to(c.ROOT).as_posix()} · 로그: eval/results/experiments.csv")


if __name__ == "__main__":
    main()
