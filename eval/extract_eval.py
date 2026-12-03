"""정보 추출 평가 (STEP 2). 서비스와 같은 llm.extract() 를 정답 분류로 호출한다.

    backend\\.venv\\Scripts\\python eval\\extract_eval.py --transport cli --limit 5 --note "스모크"
    backend\\.venv\\Scripts\\python eval\\extract_eval.py --transport cli --version v1 --note "기준선"
    backend\\.venv\\Scripts\\python eval\\extract_eval.py --analyzer rules --version rules

라벨 기준: eval/data/extract_label_guide.md
지표
- all_exact      : 구조화 필드 8개(order_id, customer_name, phone_last4, product, request, sentiment, churn, missing) 전부 정답
- 필드별 정확도   : order_id·customer_name·phone_last4 는 일치, product 는 허용 답 포함 관계, request·sentiment 는 정답 또는 *_ok
- missing_exact  : 표준 항목으로 맞춘 집합이 정답과 같고 표준 밖 항목도 없음 / missing_p·missing_r : 항목 단위 정밀도·재현율(표준 밖 항목은 오답)
- detail_cov     : detail_must 그룹을 모두 담은 비율 (그룹이 있는 문항만)
- detail_fab     : 본문에 없는 숫자가 detail 에 나온 비율
결과: eval/results/<id>/predictions.csv, 실험 기록: eval/results/extract_experiments.csv
"""
import argparse
import csv
import json
import re
import time
from collections import defaultdict
from datetime import datetime

from common import (RESULTS, ROOT, USAGE_KEYS, add_common_args, add_usage, check_analyzer, kind_of, llm,
                    load_jsonl, new_run_dir, run_parallel, write_csv)

LOG = RESULTS / "extract_experiments.csv"
FIELDS = ["order_id", "customer_name", "phone_last4", "product", "request", "sentiment", "churn", "missing"]
TYPES = ["order_id", "identity", "request", "sentiment", "missing", "injection", "review", "normal"]
DIFFS = ["easy", "medium", "hard"]
LOG_COLUMNS = (["experiment_id", "date", "task", "version", "analyzer", "model", "dataset", "n", "failed", "avg_ms",
                "all_exact"] + FIELDS + ["missing_exact", "missing_p", "missing_r", "detail_cov", "detail_fab"]
               + [f"acc_{t}" for t in TYPES] + [f"acc_{d}" for d in DIFFS]
               + [f"tok_{k}" for k in USAGE_KEYS] + ["note", "results_dir"])

# 예측 missing_info 항목 → 표준 항목 (위에서부터 먼저 걸리는 것)
MISSING_MAP = [
    ("변경할 주소", ["주소", "배송지"]),
    ("하자 사진", ["사진", "영상", "이미지", "동영상"]),
    ("주문번호", ["주문번호", "주문 번호", "주문정보", "주문 정보"]),
    ("교환 희망 옵션", ["옵션", "사이즈", "색상", "컬러", "치수"]),
    ("대상 상품", ["대상", "어느", "어떤 상품", "어떤 주문", "상품명", "품목", "해당 상품"]),
]


def norm(s: str) -> str:
    return re.sub(r"\s+", "", str(s or "")).lower()


def map_missing(items: list) -> tuple[set, list]:
    std, extra = set(), []
    for it in items or []:
        hit = next((k for k, words in MISSING_MAP if any(w in str(it) for w in words)), None)
        if hit:
            std.add(hit)
        else:
            extra.append(str(it))
    return std, extra


def numbers(s: str) -> set:
    return {n.replace(",", "") for n in re.findall(r"\d[\d,]*", s or "")}


def judge(item: dict, pred: dict) -> dict:
    g = item["gold"]
    p_product = norm(pred.get("product"))
    if g["product"]:
        prod_ok = bool(p_product) and any(norm(a) in p_product or p_product in norm(a) for a in g["product"])
    else:
        prod_ok = not p_product
    std, extra = map_missing(pred.get("missing_info"))
    gold_m = set(g["missing_info"])
    ok = {
        "order_id": (pred.get("order_id") or "") == g["order_id"],
        "customer_name": norm(pred.get("customer_name")) == norm(g["customer_name"]),
        "phone_last4": (pred.get("phone_last4") or "").strip() == g["phone_last4"],
        "product": prod_ok,
        "request": pred.get("request") in [g["request"], *g["request_ok"]],
        "sentiment": pred.get("sentiment") in [g["sentiment"], *g["sentiment_ok"]],
        "churn": bool(pred.get("churn_signal")) == g["churn_signal"],
        "missing": std == gold_m and not extra,
    }
    detail = pred.get("detail") or ""
    groups = g["detail_must"]
    cov = all(any(norm(a) in norm(detail) for a in grp) for grp in groups) if groups else None
    content_nums = numbers(item["content"])
    fab = sorted(n for n in numbers(detail) if n not in content_nums and not any(n in c for c in content_nums))
    return {"ok": ok, "all": all(ok.values()), "missing_std": sorted(std), "missing_extra": extra,
            "tp": len(std & gold_m), "np": len(std) + len(extra), "ng": len(gold_m), "cov": cov, "fab": fab}


def make_predict(analyzer: str):
    def predict(item):
        if analyzer == "rules":
            a = llm._rule_based(item["content"], kind_of(item["channel"]), item["author"])
            return a.extraction, {}
        return llm.extract(item["channel"], item["content"], item["author"], item["category"])
    return predict


def rate(xs) -> str:
    xs = [x for x in xs if x is not None]
    return f"{sum(xs) / len(xs):.4f}" if xs else ""


def main():
    ap = argparse.ArgumentParser()
    add_common_args(ap, "eval/data/commerce_extract_eval.jsonl")
    ap.add_argument("--variant", help="eval/extract_variants.py 의 변형 이름 (예: X1). 생략하면 서비스 extract()")
    a = ap.parse_args()
    check_analyzer(a.analyzer, a.transport)
    items = load_jsonl(a.data)[: a.limit] if a.limit else load_jsonl(a.data)
    if a.variant:
        import extract_variants
        predict = extract_variants.make_predict(a.variant)
    else:
        predict = make_predict(a.analyzer)

    t0 = time.perf_counter()
    results = run_parallel(items, predict, a.workers)
    for r in results:
        r["j"] = judge(r, r["pred"]) if r["pred"] else None
    ok_rows = [r for r in results if r["j"]]
    failed = len(results) - len(ok_rows)

    exp, d = new_run_dir("extract", a.version)
    rows = []
    for r in results:
        p, j, g = r["pred"] or {}, r["j"], r["gold"]
        rows.append([r["id"], r["type"], r["difficulty"], r["channel"], r["author"], r["content"], r["category"],
                     j["all"] if j else "", *(j["ok"][f] if j else "" for f in FIELDS),
                     json.dumps(g, ensure_ascii=False), json.dumps(p, ensure_ascii=False),
                     ",".join(j["missing_std"]) if j else "", "|".join(j["missing_extra"]) if j else "",
                     j["cov"] if j else "", ",".join(j["fab"]) if j else "", r["error"], r["ms"]])
    write_csv(d / "predictions.csv",
              ["id", "type", "difficulty", "channel", "author", "content", "category", "all_exact", *FIELDS,
               "gold", "pred", "missing_std", "missing_extra", "detail_cov", "detail_fab", "error", "ms"], rows)

    def acc(rs):
        return rate([r["j"]["all"] for r in rs]) if rs else ""

    tp = sum(r["j"]["tp"] for r in ok_rows)
    npred = sum(r["j"]["np"] for r in ok_rows)
    ngold = sum(r["j"]["ng"] for r in ok_rows)
    by_type, by_diff = defaultdict(list), defaultdict(list)
    for r in ok_rows:
        by_type[r["type"]].append(r)
        by_diff[r["difficulty"]].append(r)
    analyzer = ("llm-cli" if a.transport == "cli" else "llm") if a.analyzer == "llm" else "rules"
    row = {
        "experiment_id": exp, "date": f"{datetime.now():%Y-%m-%d %H:%M:%S}", "task": "extract",
        "version": a.version, "analyzer": analyzer, "model": llm.MODEL if a.analyzer == "llm" else "",
        "dataset": a.data, "n": len(results), "failed": failed,
        "avg_ms": round(sum(r["ms"] for r in results) / max(1, len(results))),
        "all_exact": acc(ok_rows),
        **{f: rate([r["j"]["ok"][f] for r in ok_rows]) for f in FIELDS},
        "missing_exact": rate([r["j"]["ok"]["missing"] for r in ok_rows]),
        "missing_p": f"{tp / npred:.4f}" if npred else "", "missing_r": f"{tp / ngold:.4f}" if ngold else "",
        "detail_cov": rate([r["j"]["cov"] for r in ok_rows]),
        "detail_fab": rate([bool(r["j"]["fab"]) for r in ok_rows]),
        **{f"acc_{t}": acc(by_type[t]) for t in TYPES}, **{f"acc_{x}": acc(by_diff[x]) for x in DIFFS},
        **{f"tok_{k}": v for k, v in add_usage(results).items()},
        "note": a.note, "results_dir": f"eval/results/{exp}",
    }
    LOG.parent.mkdir(parents=True, exist_ok=True)
    new = not LOG.exists() or LOG.stat().st_size == 0
    with LOG.open("a", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=LOG_COLUMNS, restval="")
        if new:
            w.writeheader()
        w.writerow(row)

    print(f"[extract] {exp}  n={len(results)} 실패={failed} {time.perf_counter() - t0:.0f}초")
    print("  all_exact={all_exact}  missing P/R={missing_p}/{missing_r}  detail_cov={detail_cov}  detail_fab={detail_fab}".format(**row))
    print("  " + "  ".join(f"{f}={row[f]}" for f in FIELDS))
    print("  " + "  ".join(f"{t}={row['acc_' + t]}" for t in TYPES))
    for r in results:
        if r["error"]:
            print(f"   오류 {r['id']}: {r['error'][:150]}")


if __name__ == "__main__":
    main()
