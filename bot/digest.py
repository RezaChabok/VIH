"""Bounded Telegram digest formatting with deterministic deduplication."""

from __future__ import annotations

from collections.abc import Iterable
from hashlib import sha256

from bot.telegram_bot import MAX_TELEGRAM_TEXT_UNITS, fit_telegram_message, telegram_text_units


def build_digest(messages: Iterable[str], *, max_units: int = MAX_TELEGRAM_TEXT_UNITS) -> str:
    """Combine messages without duplicates and never exceed Telegram's limit."""
    if isinstance(max_units, bool) or not isinstance(max_units, int) or max_units < 128:
        raise ValueError("max_units must be at least 128")
    unique: list[str] = []
    seen: set[str] = set()
    for message in messages:
        if not isinstance(message, str) or not message.strip():
            continue
        normalized = message.strip()
        fingerprint = sha256(normalized.encode("utf-8")).hexdigest()
        if fingerprint in seen:
            continue
        seen.add(fingerprint)
        unique.append(normalized)
    if not unique:
        return ""
    chunks: list[str] = []
    current = ""
    for message in unique:
        candidate = f"{current}\n\n{message}" if current else message
        if telegram_text_units(candidate) <= max_units:
            current = candidate
            continue
        if current:
            chunks.append(current)
        current = fit_telegram_message(message)
        if telegram_text_units(current) > max_units:
            current = current.encode("utf-16-le")[: max_units * 2].decode("utf-16-le", errors="ignore")
    if current:
        chunks.append(current)
    # The current delivery API sends one message per queue item.  Return the
    # first bounded digest; callers may use ``split_digest`` for all chunks.
    return chunks[0]


def split_digest(messages: Iterable[str], *, max_units: int = MAX_TELEGRAM_TEXT_UNITS) -> list[str]:
    """Return all bounded digest chunks for a caller that supports batching."""
    messages = list(messages)
    first = build_digest(messages, max_units=max_units)
    if not first:
        return []
    # Re-run the same deterministic packing while retaining every chunk.
    unique = []
    seen = set()
    for message in messages:
        if isinstance(message, str) and message.strip():
            key = sha256(message.strip().encode("utf-8")).hexdigest()
            if key not in seen:
                seen.add(key)
                unique.append(message.strip())
    chunks: list[str] = []
    current = ""
    for message in unique:
        candidate = f"{current}\n\n{message}" if current else message
        if telegram_text_units(candidate) <= max_units:
            current = candidate
        else:
            if current:
                chunks.append(current)
            current = fit_telegram_message(message)
    if current:
        chunks.append(current)
    return chunks
