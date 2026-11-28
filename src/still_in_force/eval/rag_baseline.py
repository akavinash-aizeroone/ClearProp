from __future__ import annotations

import json
import math
import re
from collections import Counter
from pathlib import Path
from typing import Any

TOKEN_RE = re.compile(r"[a-z0-9-]+")


def _tokenize(text: str) -> list[str]:
    """Tokenize text into lowercase alphanumeric/hyphenated terms for BM25."""
    return TOKEN_RE.findall(text.lower())


class BM25Retriever:
    """Deterministic BM25 retriever (top_k=5) over the exact pinned Federal Register AD corpus."""

    def __init__(self, corpus_path: Path, k1: float = 1.5, b: float = 0.75) -> None:
        self.k1 = k1
        self.b = b
        self.docs: list[dict[str, Any]] = []
        if corpus_path.exists():
            for line in corpus_path.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    self.docs.append(json.loads(line))

        self.doc_tokens: list[list[str]] = []
        self.doc_freqs: list[Counter[str]] = []
        df: Counter[str] = Counter()
        for doc in self.docs:
            text = " ".join([
                str(doc.get("ad_number", "")),
                str(doc.get("title", "")),
                str(doc.get("summary", "")),
                str(doc.get("body_snippet", "")),
                " ".join(doc.get("models", []) or []),
            ])
            toks = _tokenize(text)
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


def answer_with_rag_baseline(query: str, retriever: BM25Retriever, top_k: int = 5) -> dict[str, Any]:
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
