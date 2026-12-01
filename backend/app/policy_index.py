"""이용정책 Markdown → 청크(jsonl).

    backend\\.venv\\Scripts\\python -m app.policy_index            # 기본(항 단위) → policy/policy_chunks.jsonl
    backend\\.venv\\Scripts\\python -m app.policy_index --mode article --out policy/policy_chunks_article.jsonl

청킹 방식
- para   : 모든 조를 항(①②…) 단위로 자른다. 항이 하나뿐인 조는 조 단위. chunk_id = P05-2
- article: 조 단위로 자르고, 본문이 MAX_CHARS를 넘는 조만 항 단위로 자른다(설계안 원안). chunk_id = P05 또는 P05-2
각 청크 본문 앞에 "커머스 이용정책 > 제5조(반품·교환 기간)" 경로를 붙인다(contextual chunk).
"""
import argparse
import json
import re
from pathlib import Path

POLICY_DIR = Path(__file__).resolve().parent.parent / "policy"
POLICY_MD = POLICY_DIR / "commerce_policy.md"
CHUNKS_PATH = POLICY_DIR / "policy_chunks.jsonl"
DOC_TITLE = "커머스 이용정책"
MAX_CHARS = 300
CIRCLED = "①②③④⑤⑥⑦⑧⑨⑩⑪⑫⑬⑭⑮⑯⑰⑱⑲⑳"

ARTICLE_RE = re.compile(r"^## 제(\d+)조\s*\((.+?)\)\s*$", re.M)


def parse_articles(md: str) -> list[dict]:
    """[{no, title, paras: [(항 번호, 문장)]}]"""
    md = re.sub(r"<!--.*?-->", "", md, flags=re.S)
    heads = list(ARTICLE_RE.finditer(md))
    out = []
    for i, m in enumerate(heads):
        end = heads[i + 1].start() if i + 1 < len(heads) else len(md)
        body = md[m.end():end].strip()
        parts = re.split(rf"\n(?=[{CIRCLED}])", body)
        paras = [(CIRCLED.index(p[0]) + 1 if p[0] in CIRCLED else 1, p.strip()) for p in parts if p.strip()]
        out.append({"no": int(m.group(1)), "title": m.group(2).strip(), "paras": paras})
    return out


def make_chunks(articles: list[dict], mode: str = "para", max_chars: int = MAX_CHARS) -> list[dict]:
    chunks = []
    for a in articles:
        path = f"{DOC_TITLE} > 제{a['no']}조({a['title']})"
        body = "\n".join(t for _, t in a["paras"])
        split = len(a["paras"]) > 1 and (mode == "para" or len(body) > max_chars)
        units = [(f"P{a['no']:02d}-{n}", f"제{a['no']}조 제{n}항", t) for n, t in a["paras"]] if split \
            else [(f"P{a['no']:02d}", f"제{a['no']}조", body)]
        for cid, ref, text in units:
            chunks.append({"clause_id": cid, "ref": ref, "article": a["no"], "title": a["title"],
                           "path": path, "body": text, "text": f"{path}\n{text}"})
    return chunks


def build(mode: str = "para", out: Path = CHUNKS_PATH) -> list[dict]:
    chunks = make_chunks(parse_articles(POLICY_MD.read_text(encoding="utf-8")), mode)
    with open(out, "w", encoding="utf-8") as f:
        for c in chunks:
            f.write(json.dumps(c, ensure_ascii=False) + "\n")
    return chunks


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["para", "article"], default="para")
    ap.add_argument("--out", type=Path, default=CHUNKS_PATH)
    args = ap.parse_args()
    cs = build(args.mode, args.out)
    print(f"{len(cs)}개 청크 → {args.out}")
    for c in cs:
        print(f"  {c['clause_id']:7s} {len(c['body']):4d}자  {c['body'][:50]}")
