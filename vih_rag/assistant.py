"""Deterministic, retrieval-only answer formatting for a future chat adapter."""

from __future__ import annotations

from typing import Any

from vih_rag.store import LocalRAGStore, RAGError

NO_EVIDENCE_FA = "شواهد کافی در پایگاه دانش پیدا نشد."
NO_EVIDENCE_EN = "Insufficient evidence was found in the knowledge base."


def answer_from_retrieval(
    store: LocalRAGStore,
    query: str,
    *,
    limit: int = 5,
    language: str = "fa",
) -> dict[str, Any]:
    """Return only source-bound evidence; never invent an answer or fetch URLs."""
    if language not in {"fa", "en"}:
        raise RAGError("language must be 'fa' or 'en'")
    hits = store.search(query, limit=limit)
    if not hits:
        return {
            "mode": "retrieval_only",
            "query": query,
            "answer": NO_EVIDENCE_FA if language == "fa" else NO_EVIDENCE_EN,
            "evidence": [],
        }
    evidence = []
    for hit in hits:
        evidence.append({
            "citation": hit["citation"],
            "title": hit["title"],
            "source": hit["source"],
            "published_at": hit.get("published_at", ""),
            "url": hit["url"],
            "excerpt": hit["excerpt"],
        })
    return {
        "mode": "retrieval_only",
        "query": query,
        "answer": "نتایج مرتبط بر اساس شواهد ذخیره‌شده:" if language == "fa" else "Relevant results from stored evidence:",
        "evidence": evidence,
    }
