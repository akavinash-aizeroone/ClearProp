from __future__ import annotations

import json
import math
import re
from collections import Counter
from pathlib import Path
from typing import Any

TOKEN_RE = re.compile(r"[a-z0-9-]+")


def _tokenize(text: str) -> list[str]:
    """Tokenize text into lowercase alphanumeric/hyphenated terms for retrieval."""
    return TOKEN_RE.findall(text.lower())


def _load_corpus_docs(corpus_path: Path) -> list[dict[str, Any]]:
    docs: list[dict[str, Any]] = []
    if corpus_path.exists():
        for line in corpus_path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                docs.append(json.loads(line))
    return docs


def _doc_text(doc: dict[str, Any]) -> str:
    return " ".join([
        str(doc.get("ad_number", "")),
        str(doc.get("title", "")),
        str(doc.get("summary", "")),
        str(doc.get("body_snippet", "")),
        " ".join(doc.get("models", []) or []),
    ])


class BM25Retriever:
    """Deterministic BM25 retriever (top_k=5) over the exact pinned Federal Register AD corpus."""

    def __init__(self, corpus_path: Path, k1: float = 1.5, b: float = 0.75) -> None:
        self.k1 = k1
        self.b = b
        self.docs: list[dict[str, Any]] = _load_corpus_docs(corpus_path)

        self.doc_tokens: list[list[str]] = []
        self.doc_freqs: list[Counter[str]] = []
        df: Counter[str] = Counter()
        for doc in self.docs:
            toks = _tokenize(_doc_text(doc))
            self.doc_tokens.append(toks)
            cnt = Counter(toks)
            self.doc_freqs.append(cnt)
            for term in cnt:
                df[term] += 1

        self.n_docs = len(self.docs)
        self.avg_dl = (sum(len(t) for t in self.doc_tokens) / self.n_docs) if self.n_docs else 1.0
        self.idf = {
            term: math.log(1.0 + (self.n_docs - freq + 0.5) / (freq + 0.5))
            for term, freq in df.items()
        }

    def search(self, query: str, top_k: int = 5) -> list[dict[str, Any]]:
        """Return the top-k matching corpus documents ranked by Okapi BM25 score."""
        q_terms = _tokenize(query)
        scored: list[tuple[float, int]] = []
        for idx, cnt in enumerate(self.doc_freqs):
            dl = len(self.doc_tokens[idx]) or 1
            score = 0.0
            for term in q_terms:
                if term not in cnt:
                    continue
                tf = cnt[term]
                idf = self.idf.get(term, 0.0)
                denom = tf + self.k1 * (1.0 - self.b + self.b * (dl / self.avg_dl))
                score += idf * ((tf * (self.k1 + 1.0)) / denom)
            if score > 0.0:
                scored.append((score, idx))
        scored.sort(key=lambda x: x[0], reverse=True)
        return [
            {**self.docs[idx], "score": round(sc, 4)}
            for sc, idx in scored[:top_k]
        ]


class TFIDFCosineRetriever:
    """Deterministic sublinear TF-IDF cosine vector retriever over the pinned AD corpus."""

    def __init__(self, corpus_path: Path) -> None:
        self.docs: list[dict[str, Any]] = _load_corpus_docs(corpus_path)
        self.n_docs = len(self.docs)

        raw_counts: list[Counter[str]] = []
        df: Counter[str] = Counter()
        for doc in self.docs:
            cnt = Counter(_tokenize(_doc_text(doc)))
            raw_counts.append(cnt)
            for term in cnt:
                df[term] += 1

        self.idf = {
            term: math.log((1.0 + self.n_docs) / (1.0 + freq)) + 1.0
            for term, freq in df.items()
        }
        self.doc_vecs: list[dict[str, float]] = []
        for cnt in raw_counts:
            vec = {t: (1.0 + math.log(tf)) * self.idf[t] for t, tf in cnt.items() if tf > 0}
            norm = math.sqrt(sum(v * v for v in vec.values())) or 1.0
            self.doc_vecs.append({t: v / norm for t, v in vec.items()})

    def search(self, query: str, top_k: int = 5) -> list[dict[str, Any]]:
        """Return top-k documents ranked by TF-IDF cosine similarity."""
        q_cnt = Counter(_tokenize(query))
        q_vec = {
            t: (1.0 + math.log(tf)) * self.idf[t]
            for t, tf in q_cnt.items()
            if tf > 0 and t in self.idf
        }
        q_norm = math.sqrt(sum(v * v for v in q_vec.values())) or 1.0
        q_unit = {t: v / q_norm for t, v in q_vec.items()}
        if not q_unit:
            return []

        scored: list[tuple[float, int]] = []
        for idx, dvec in enumerate(self.doc_vecs):
            sim = sum(w * dvec.get(t, 0.0) for t, w in q_unit.items())
            if sim > 0.0:
                scored.append((sim, idx))
        scored.sort(key=lambda x: x[0], reverse=True)
        return [
            {**self.docs[idx], "score": round(sc, 4)}
            for sc, idx in scored[:top_k]
        ]


class HybridRRFRetriever:
    """Reciprocal Rank Fusion (k=60) combining BM25 and TF-IDF Cosine vector retrieval."""

    def __init__(self, bm25: BM25Retriever, vector: TFIDFCosineRetriever, rrf_k: int = 60) -> None:
        self.bm25 = bm25
        self.vector = vector
        self.rrf_k = rrf_k
        self.by_ad = {d.get("ad_number"): d for d in bm25.docs if d.get("ad_number")}

    def search(self, query: str, top_k: int = 5) -> list[dict[str, Any]]:
        scores: dict[str, float] = {}
        for hits in (self.bm25.search(query, top_k=max(10, top_k * 2)), self.vector.search(query, top_k=max(10, top_k * 2))):
            for rank, h in enumerate(hits, start=1):
                ad = h.get("ad_number")
                if ad:
                    scores[ad] = scores.get(ad, 0.0) + 1.0 / (self.rrf_k + rank)
        ranked = sorted(scores.items(), key=lambda x: x[1], reverse=True)[:top_k]
        return [
            {**self.by_ad[ad], "score": round(sc, 4)}
            for ad, sc in ranked
            if ad in self.by_ad
        ]


def answer_with_rag_baseline(query: str, retriever: Any, top_k: int = 5) -> dict[str, Any]:
    """Fair naive RAG decision rule: return top-ranked retrieved AD (never models graph supersession or INCOMPLETE)."""
    hits = retriever.search(query, top_k=top_k)
    if not hits:
        return {"predicted_verdict": "UNKNOWN", "predicted_ad": None, "top_hits": []}
    top = hits[0]
    return {
        "predicted_verdict": "ACTIVE",
        "predicted_ad": top.get("ad_number"),
        "top_hits": [{"ad_number": h.get("ad_number"), "score": h.get("score"), "title": h.get("title")} for h in hits],
    }
