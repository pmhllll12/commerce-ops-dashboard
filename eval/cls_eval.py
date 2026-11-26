"""분류 평가: backend/app/llm.py 의 classify() 를 직접 호출해 정답 라벨과 비교한다.

  python eval/cls_eval.py --data eval/data/commerce_cls_eval.jsonl --limit 5 --note "스모크"
  python eval/cls_eval.py --data eval/data/commerce_cls_holdout.jsonl --version v1 --note "기준선"

지표: accuracy, macro-F1, 라벨별 F1, 난이도별 정확도, 혼동행렬.
결과: eval/results/<타임스탬프>_cls_<version>/{predictions.csv, confusion_matrix.csv, confusion_matrix.md}
      + eval/results/experiments.csv 에 1행 누적.
"""
import argparse
from collections import defaultdict
from datetime import datetime

import common as c

REFUSED, ERROR = "거절", "오류"


def make_predict(analyzer: str):
    def predict(item):
        channel, content = c.split_question(item["question"])
        if analyzer == "rules":
            return c.llm._rule_based(content, c.kind_of(channel)).classification, {}
        return c.llm.classify(channel, content)

    return predict


def metrics(results):
    for r in results:
        r["gold"] = r["answer"]
        r["label"] = REFUSED if r["error"] == "거절" else ERROR if r["error"] else r["pred"]["category"]
        r["correct"] = r["label"] == r["gold"]
    n = len(results)
    per = {}
    for lab in c.LABELS:
        tp = sum(r["gold"] == lab and r["label"] == lab for r in results)
        fp = sum(r["gold"] != lab and r["label"] == lab for r in results)
        fn = sum(r["gold"] == lab and r["label"] != lab for r in results)
        p, rc = tp / (tp + fp) if tp + fp else 0.0, tp / (tp + fn) if tp + fn else 0.0
        per[lab] = {"support": tp + fn, "precision": p, "recall": rc, "f1": 2 * p * rc / (p + rc) if p + rc else 0.0}
    # --limit 부분집합에서 등장하지 않은 라벨이 macro-F1 을 끌어내리지 않도록 등장한 라벨만 평균
    present = [l for l in c.LABELS if any(r["gold"] == l or r["label"] == l for r in results)] or c.LABELS
    by_diff = defaultdict(list)
    for r in results:
        by_diff[r.get("difficulty", "")].append(r["correct"])
    cols = c.LABELS + sorted({r["label"] for r in results} - set(c.LABELS))
    conf = {g: {p: 0 for p in cols} for g in c.LABELS}
    for r in results:
        conf[r["gold"]][r["label"]] += 1
    return {"n": n, "accuracy": sum(r["correct"] for r in results) / n if n else 0.0,
            "macro_f1": sum(per[l]["f1"] for l in present) / len(present), "per": per,
            "diff": {d: (sum(v) / len(v), len(v)) for d, v in by_diff.items()}, "cols": cols, "conf": conf,
            "failed": sum(bool(r["error"]) for r in results),
            "wrong": [r for r in results if not r["correct"]]}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    c.add_common_args(ap, "eval/data/commerce_cls_eval.jsonl")
    ap.add_argument("--variant", help="eval/cls_variants.py 의 프롬프트 변형 이름 (예: A0). 생략하면 서비스 classify()")
    a = ap.parse_args()
    c.check_analyzer(a.analyzer, a.transport)
    predict = make_predict(a.analyzer)
    if a.variant:
        import cls_variants

        predict = cls_variants.make_predict(a.variant)
        if a.version == "v1":
            a.version = a.variant
        a.note = a.note or cls_variants.VARIANTS[a.variant][0]

    items = c.load_jsonl(a.data)[: a.limit]
    model = c.llm.MODEL if a.analyzer == "llm" else "rules"
    print(f"{len(items)}문항 분류 평가 ({model}, workers={a.workers})")
    results = c.run_parallel(items, predict, a.workers)
    m = metrics(results)
    exp, out = c.new_run_dir("cls", a.version)

    c.write_csv(out / "predictions.csv",
                ["id", "difficulty", "question", "gold", "pred", "correct", "confidence", "votes", "reason", "confusable",
                 "review", "ms", "error"],
                [[r["id"], r.get("difficulty", ""), r["question"], r["gold"], r["label"], r["correct"],
                  (r["pred"] or {}).get("confidence", ""), (r["pred"] or {}).get("votes", ""),
                  (r["pred"] or {}).get("reason") or (r["pred"] or {}).get("decision", ""), r.get("confusable", ""),
                  r.get("review", ""),
                  r.get("confusable", ""), r["ms"], r["error"]] for r in results])
    header = ["정답\\예측"] + m["cols"] + ["합계"]
    rows = [[g] + [m["conf"][g][p] for p in m["cols"]] + [sum(m["conf"][g].values())] for g in c.LABELS]
    rows.append(["합계"] + [sum(m["conf"][g][p] for g in c.LABELS) for p in m["cols"]] + [m["n"]])
    c.write_csv(out / "confusion_matrix.csv", header, rows)
    md = [f"# {exp}", "", f"- 분석기: {model} · 데이터: {a.data} (n={m['n']}) · 메모: {a.note}",
          f"- accuracy {m['accuracy']:.3f} · macro-F1 {m['macro_f1']:.3f} · 실패 {m['failed']}", "",
          "| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    md += ["| " + " | ".join(str(x) for x in r) + " |" for r in rows]
    (out / "confusion_matrix.md").write_text("\n".join(md) + "\n", encoding="utf-8")

    tok = c.add_usage(results)
    ms = [r["ms"] for r in results]
    c.append_log({
        "experiment_id": exp, "date": f"{datetime.now():%Y-%m-%d %H:%M:%S}", "task": "cls", "version": a.version,
        "analyzer": "llm-cli" if a.analyzer == "llm" and a.transport == "cli" else a.analyzer, "model": model, "dataset": a.data,
        "n": m["n"], "failed": m["failed"], "avg_ms": round(sum(ms) / len(ms)) if ms else "",
        "accuracy": f"{m['accuracy']:.4f}", "macro_f1": f"{m['macro_f1']:.4f}",
        **{f"f1_{l}": f"{m['per'][l]['f1']:.4f}" for l in c.LABELS},
        **{f"acc_{d}": f"{m['diff'][d][0]:.4f}" for d in c.DIFFS if d in m["diff"]},
        **{f"tok_{k}": v for k, v in tok.items()}, "note": a.note, "results_dir": out.relative_to(c.ROOT).as_posix()})

    print(f"\n정확도 {m['accuracy']:.1%} · macro-F1 {m['macro_f1']:.3f} · 실패 {m['failed']}")
    print("난이도별:", ", ".join(f"{d} {m['diff'][d][0]:.0%}({m['diff'][d][1]})" for d in c.DIFFS if d in m["diff"]))
    print("라벨별 F1:", ", ".join(f"{l} {m['per'][l]['f1']:.2f}" for l in c.LABELS))
    print(f"토큰: {tok}")
    for r in m["wrong"]:
        print(f"  오답 {r['id']} [{r.get('difficulty', '')}] 정답={r['gold']} 예측={r['label']} | {r['question'][:60]} {r['error']}")
    print(f"\n결과: {out.relative_to(c.ROOT).as_posix()} · 로그: eval/results/experiments.csv")


if __name__ == "__main__":
    main()
