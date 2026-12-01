"""이용정책 검색: Vector(e5, 메모리 numpy) / BM25(kiwipiepy) / Hybrid(RRF) / Hybrid+Rerank.

FDE search.py의 retrieve() 구성을 옮겼다. 청크가 수십 개라 Chroma 대신 메모리 행렬을 쓴다.

    from app.policy_search import search_policy
    search_policy("단순변심 반품 기간")      # → {"results": [{clause_id, title, text, score}], "method", "message"}

임베딩·리랭커 모델을 불러오지 못하면 BM25만으로 검색한다(서비스가 멈추지 않게).
"""
import json
import logging
import re
from functools import lru_cache
from pathlib import Path
from typing import Optional

from .policy_index import CHUNKS_PATH, build

log = logging.getLogger(__name__)

# Phase 1 검색 평가(2026-12-01)로 채택: bge-m3 hybrid 후보 5개 → bge-reranker-v2-m3
#   dev 최종정답률 0.89 / holdout 0.875 (FDE 구성 e5-small + mmarco는 0.76 / 0.75)
EMBED_MODEL = "BAAI/bge-m3"
RERANKER_MODEL = "BAAI/bge-reranker-v2-m3"
POOL = 20          # RRF에 넣을 방식별 후보 수
RRF_K = 60
RERANK_CANDIDATES = 5
TOP_K = 3
METHODS = ("vector", "bm25", "hybrid", "rerank")
DEFAULT_METHOD = "rerank"
# "관련 조항 없음" 임계값(방식별 점수 기준, dev 100건에서 탐색). None이면 끄기.
# rerank: bge-reranker-v2-m3 점수, bm25: 글자 2-gram BM25 점수(모델 로딩 실패 시 대체 경로)
THRESHOLDS: dict[str, Optional[float]] = {"vector": None, "bm25": 3.625, "hybrid": None, "rerank": 0.002}
NO_MATCH = "관련 조항 없음"

# 내용어 품사(FDE와 동일): 체언, 용언 어간, 일반부사, 어근, 외국어, 한자, 숫자
CONTENT_TAGS = ("N", "VV", "VA", "MAG", "XR", "SL", "SH", "SN")


@lru_cache(maxsize=1)
def _kiwi():
    """kiwipiepy 형태소 분석기. 불러오지 못하면 None(예: Windows 애플리케이션 제어가 DLL을 차단)."""
    try:
        from kiwipiepy import Kiwi
        return Kiwi()
    except Exception as e:
        log.warning("kiwipiepy 로딩 실패 → 글자 2-gram 토크나이저 사용: %s", e)
        return None


def tokenize_bigram(text: str) -> list[str]:
    """형태소 분석 없이: 공백·기호로 나눈 어절 + 한글 어절의 글자 2-gram(조사가 붙어도 겹치게)."""
    out = []
    for w in re.findall(r"[가-힣]+|[a-z0-9]+", text.lower()):
        if re.fullmatch(r"[가-힣]+", w) and len(w) > 1:
            out += [w[i:i + 2] for i in range(len(w) - 1)]
        else:
            out.append(w)
    return out


def tokenizer_name() -> str:
    return "kiwi" if _kiwi() is not None else "bigram"


def tokenize(text: str) -> list[str]:
    kiwi = _kiwi()
    if kiwi is None:
        return tokenize_bigram(text)
    return [t.form.lower() for t in kiwi.tokenize(text) if t.tag.startswith(CONTENT_TAGS)]


@lru_cache(maxsize=4)
def _embedder(name: str = EMBED_MODEL):
    from sentence_transformers import SentenceTransformer
    return SentenceTransformer(name, device="cpu")


@lru_cache(maxsize=4)
def _reranker(name: str = RERANKER_MODEL):
    from sentence_transformers import CrossEncoder
    return CrossEncoder(name, device="cpu")


def _prefixes(embed_model: str) -> tuple[str, str]:
    """(질문 접두어, 문서 접두어). e5는 'query: '/'passage: ' 규칙, bge-m3는 접두어 없음."""
    return ("query: ", "passage: ") if "e5" in embed_model else ("", "")


class PolicyIndex:
    def __init__(self, chunks_path: Path = CHUNKS_PATH, embed_model: str = EMBED_MODEL,
                 reranker_model: str = RERANKER_MODEL):
        self.embed_model, self.reranker_model = embed_model, reranker_model
        if not Path(chunks_path).exists():
            build(out=Path(chunks_path))
        self.rows = [json.loads(l) for l in open(chunks_path, encoding="utf-8") if l.strip()]
        from rank_bm25 import BM25Okapi
        self.bm25 = BM25Okapi([tokenize(r["text"]) for r in self.rows])
        self._emb = None

    # ── vector ──
    def _matrix(self):
        if self._emb is None:
            doc_prefix = _prefixes(self.embed_model)[1]
            self._emb = _embedder(self.embed_model).encode([doc_prefix + r["text"] for r in self.rows],
                                                           normalize_embeddings=True)
        return self._emb

    def vector(self, query: str, k: int = TOP_K) -> list[dict]:
        q = _embedder(self.embed_model).encode(_prefixes(self.embed_model)[0] + query, normalize_embeddings=True)
        sims = self._matrix() @ q
        top = sims.argsort()[::-1][:k]
        return [self._hit(i, float(sims[i])) for i in top]

    # ── bm25 ──
    def bm25_search(self, query: str, k: int = TOP_K) -> list[dict]:
        scores = self.bm25.get_scores(tokenize(query))
        top = sorted(range(len(self.rows)), key=lambda i: scores[i], reverse=True)[:k]
        return [self._hit(i, float(scores[i])) for i in top]

    # ── hybrid(RRF) ──
    def hybrid(self, query: str, k: int = TOP_K, pool: int = POOL, rrf_k: int = RRF_K) -> list[dict]:
        merged: dict[str, dict] = {}
        for results in (self.vector(query, pool), self.bm25_search(query, pool)):
            for rank, r in enumerate(results, start=1):
                m = merged.setdefault(r["clause_id"], {**r, "score": 0.0})
                m["score"] += 1 / (rrf_k + rank)
        out = sorted(merged.values(), key=lambda m: m["score"], reverse=True)[:k]
        return [{**m, "score": round(m["score"], 6)} for m in out]

    # ── hybrid + rerank ──
    def rerank(self, query: str, k: int = TOP_K, candidates: int = RERANK_CANDIDATES) -> list[dict]:
        cands = self.hybrid(query, candidates)
        if not cands:
            return []
        scores = _reranker(self.reranker_model).predict([(query, c["text"]) for c in cands], batch_size=32)
        ranked = sorted(zip(cands, scores), key=lambda x: float(x[1]), reverse=True)[:k]
        return [{**c, "score": round(float(s), 4)} for c, s in ranked]

    def search(self, query: str, method: str = DEFAULT_METHOD, k: int = TOP_K) -> list[dict]:
        fn = {"vector": self.vector, "bm25": self.bm25_search, "hybrid": self.hybrid, "rerank": self.rerank}[method]
        return fn(query, k)

    def _hit(self, i: int, score: float) -> dict:
        r = self.rows[i]
        return {"clause_id": r["clause_id"], "ref": r["ref"], "title": r["title"], "text": r["text"],
                "body": r["body"], "score": round(score, 4)}


@lru_cache(maxsize=1)
def default_index() -> PolicyIndex:
    return PolicyIndex()


@lru_cache(maxsize=1)
def _clause_rows() -> dict:
    if not CHUNKS_PATH.exists():
        build()
    rows = [json.loads(l) for l in open(CHUNKS_PATH, encoding="utf-8") if l.strip()]
    return {r["clause_id"]: r for r in rows}


def clauses(ids: list[str]) -> list[dict]:
    """clause_id → {clause_id, ref, title, body} (화면 표시용, 모델 로딩 없음). 없는 ID는 건너뛴다."""
    rows = _clause_rows()
    return [{k: rows[i][k] for k in ("clause_id", "ref", "title", "body")} for i in ids if i in rows]


def warmup() -> None:
    """서버 시작 시 백그라운드에서 모델을 미리 불러온다(첫 처리안 지연 방지). 실패해도 무시."""
    try:
        search_policy("반품 기간")
    except Exception as e:
        log.warning("policy search warmup 실패: %s", e)


def search_policy(query: str, category: Optional[str] = None, k: int = TOP_K,
                  method: str = DEFAULT_METHOD, index: Optional[PolicyIndex] = None) -> dict:
    """search_policy 도구의 실제 구현.

    반환: {"results": [{clause_id, title, text, score}], "method": 실제 쓴 방식, "message": 없으면 NO_MATCH}
    임베딩·리랭커 로딩이 실패하면 BM25로 대체하고 method에 "bm25(fallback)"을 남긴다.
    """
    idx = index or default_index()
    # category는 질의에 붙이지 않는다(Phase 1 검색 평가는 category 없이 측정). 호출 기록용으로만 받는다.
    q = query.strip()
    used = method
    try:
        hits = idx.search(q, method, k)
    except Exception as e:  # 모델 다운로드·로딩 실패 등
        log.warning("policy search %s 실패 → BM25 대체: %s", method, e)
        used = "bm25(fallback)"
        hits = idx.bm25_search(q, k)
    th = THRESHOLDS.get(used if used in THRESHOLDS else "bm25")
    if used.startswith("bm25"):
        hits = [h for h in hits if h["score"] > 0]  # 겹치는 단어가 하나도 없으면 제외
    if th is not None:
        hits = [h for h in hits if h["score"] >= th]
    results = [{f: h[f] for f in ("clause_id", "title", "text", "score")} for h in hits]
    return {"results": results, "method": used, "message": "" if results else NO_MATCH}


if __name__ == "__main__":
    import sys

    q = " ".join(sys.argv[1:]) or "단순변심 반품 기간"
    idx = default_index()
    print("tokens:", tokenize(q))
    for m in METHODS:
        print(f"[{m}]")
        for r in idx.search(q, m, 3):
            print(f"  {r['score']:8.4f}  {r['clause_id']:6s} {r['body'][:60]!r}")
