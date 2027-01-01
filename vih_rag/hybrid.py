"""Dependency-free hybrid retrieval orchestration.

The lexical FTS5 store remains authoritative.  A future local embedding index
can provide ranked article IDs through the injected ``semantic_search``
callable; this module fuses the two rankings without downloading a model or
making network calls.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any

from vih_rag.store import LocalRAGStore


def reciprocal_rank_fusion(
    lexical: Iterable[dict[str, Any]],
    semantic: Iterable[dict[str, Any]],
    *,
    limit: int = 5,
    k: int = 60,
) -> list[dict[str, Any]]:
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
        raise ValueError("limit must be a positive integer")
    if isinstance(k, bool) or not isinstance(k, int) or k < 1:
        raise ValueError("k must be a positive integer")
    combined: dict[str, dict[str, Any]] = {}
    for rank, item in enumerate(lexical, 1):
        article_id = item.get("article_id")
        if not isinstance(article_id, str) or not article_id:
            continue
        target = combined.setdefault(article_id, {"article_id": article_id, "rrf_score": 0.0})
        target["rrf_score"] += 1 / (k + rank)
        target.setdefault("lexical", item)
    for rank, item in enumerate(semantic, 1):
        article_id = item.get("article_id") if isinstance(item, dict) else item
        if not isinstance(article_id, str) or not article_id:
            continue
        target = combined.setdefault(article_id, {"article_id": article_id, "rrf_score": 0.0})
        target["rrf_score"] += 1 / (k + rank)
        target.setdefault("semantic", item)
    ranked = sorted(combined.values(), key=lambda item: (-item["rrf_score"], item["article_id"]))
    return ranked[:limit]


def hybrid_search(
    store: LocalRAGStore,
    query: str,
    *,
    semantic_search: Callable[[str, int], Iterable[dict[str, Any]]] | None = None,
    limit: int = 5,
) -> dict[str, Any]:
    lexical = store.search(query, limit=limit)
    semantic = semantic_search(query, limit) if semantic_search else []
    fused = reciprocal_rank_fusion(lexical, semantic, limit=limit)
    lexical_by_id = {item["article_id"]: item for item in lexical}
    results = []
    for item in fused:
        if item["article_id"] in lexical_by_id:
            results.append({**lexical_by_id[item["article_id"]], "rrf_score": item["rrf_score"]})
        else:
            results.append(item)
    return {
        "mode": "hybrid_rrf" if semantic_search else "fts5_fallback",
        "query": query,
        "results": results,
    }
