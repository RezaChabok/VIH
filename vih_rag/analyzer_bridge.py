"""Explicit retrieval-to-analysis bridge with local citation remapping."""

from __future__ import annotations

from typing import Any

from vih_ai.analyzer import (
    MAX_ARTICLE_TEXT_CHARACTERS,
    MAX_EXCERPT_CHARACTERS,
    analyze_article,
)
from vih_rag.store import LocalRAGStore, RAGError

MAX_BRIDGE_EXCERPTS = 12


def analyze_search_results(
    store: LocalRAGStore,
    query: str,
    provider,
    model: str,
    *,
    limit: int = 5,
) -> dict[str, Any]:
    """Analyze each locally retrieved hit; provider behavior is explicitly injected.

    This function performs no fetching, authentication, persistence, or messaging.
    Each analyzer call receives one article's retrieved excerpt, and the analyzer's
    validated local evidence ids are mapped back to the exact FTS5 chunk citation.
    """
    hits = store.search(query, limit=limit)
    results = []
    for hit in hits:
        if not isinstance(hit, dict):
            raise RAGError("Local search returned an invalid result record")
        article_id = hit.get("article_id")
        chunk_id = hit.get("chunk_id")
        citation = hit.get("citation")
        excerpt = hit.get("excerpt")
        if (
            not isinstance(article_id, str)
            or not isinstance(chunk_id, str)
            or citation != f"[{chunk_id}]"
            or not isinstance(excerpt, str)
            or not excerpt.strip()
        ):
            raise RAGError("Local search result is missing a source-bound citation or excerpt")
        if len(excerpt) > MAX_ARTICLE_TEXT_CHARACTERS:
            raise RAGError("Retrieved excerpt exceeds the analyzer's combined character limit")

        excerpt_parts = [
            excerpt[offset:offset + MAX_EXCERPT_CHARACTERS]
            for offset in range(0, len(excerpt), MAX_EXCERPT_CHARACTERS)
        ]
        if not excerpt_parts or len(excerpt_parts) > MAX_BRIDGE_EXCERPTS:
            raise RAGError("Retrieved excerpt cannot fit within the analyzer's local input limits")

        excerpts = [
            {"id": f"e{index + 1}", "text": text}
            for index, text in enumerate(excerpt_parts)
        ]
        article = {
            "id": article_id,
            "title": hit.get("title"),
            "source": hit.get("source"),
            "published_at": hit.get("published_at", ""),
            "excerpts": excerpts,
        }
        analysis = analyze_article(article, provider, model)
        evidence_citations = []
        for excerpt_id in analysis["evidence"]:
            if not any(item["id"] == excerpt_id for item in excerpts):
                raise RAGError("Analyzer evidence did not map to a supplied retrieval excerpt")
            if citation not in evidence_citations:
                evidence_citations.append(citation)

        analysis["evidence"] = evidence_citations
        results.append(
            {
                "article_id": article_id,
                "citation": citation,
                "title": article["title"],
                "source": article["source"],
                "published_at": article["published_at"],
                "url": hit.get("url"),
                "char_start": hit.get("char_start"),
                "char_end": hit.get("char_end"),
                "excerpt": excerpt,
                "analysis": analysis,
            }
        )

    return {
        "mode": "local_fts5_then_injected_analyzer",
        "query": query,
        "result_count": len(results),
        "results": results,
    }
