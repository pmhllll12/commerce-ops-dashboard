"""저장된 처리안 결과를 현재 심사 기준(answer_eval.JUDGE_VERSION)으로 다시 심사한다. 처리안은 다시 만들지 않는다.

    backend\\.venv\\Scripts\\python eval\\answer_rejudge.py eval/results/<실행 폴더> [...]

결과는 실행 폴더의 results_<심사 버전>.jsonl 에 저장한다 (원래 results.jsonl 은 그대로 둔다).
"""
import json
import sys
from pathlib import Path

import answer_eval as ae
import cli_transport

cli_transport.install()
for d in map(Path, sys.argv[1:]):
    rows = [json.loads(l) for l in (d / "results.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    for r in rows:
        r["grade"].pop("unsupported", None)
        r["grade"].pop("unsupported_claims", None)
    ae.judge(rows, 4)
    judged = [r for r in rows if "unsupported" in r["grade"]]
    with open(d / f"results_{ae.JUDGE_VERSION}.jsonl", "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(d.name, f"{ae.JUDGE_VERSION} 심사 {len(judged)}/{len(rows)}건", "단정",
          sum(r["grade"]["unsupported"] for r in judged), flush=True)
