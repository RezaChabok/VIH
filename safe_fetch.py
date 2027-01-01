"""Bounded, allowlisted HTTP fetching for optional article extraction.

This module is deliberately not used by the daily feed unless
``VIH_ENABLE_ARTICLE_FETCH=1`` is set.  API-provided article text remains the
default, so enabling extraction is an explicit operational choice.
"""

from __future__ import annotations

import ipaddress
import socket
from urllib.parse import urlsplit

import requests


class UnsafeFetchError(ValueError):
    """The URL or response is outside the extraction policy."""


MAX_FETCH_BYTES = 2 * 1024 * 1024
DEFAULT_ALLOWED_HOSTS = ("medium.com",)


def _allowed_host(hostname: str, allowed_hosts: tuple[str, ...]) -> bool:
    host = hostname.rstrip(".").lower()
    return any(host == allowed or host.endswith("." + allowed) for allowed in allowed_hosts)


def validate_fetch_url(url: str, *, allowed_hosts: tuple[str, ...] = DEFAULT_ALLOWED_HOSTS) -> str:
    if not isinstance(url, str) or len(url) > 2048:
        raise UnsafeFetchError("article URL is invalid")
    try:
        parts = urlsplit(url)
        hostname = parts.hostname
        port = parts.port
    except ValueError as exc:
        raise UnsafeFetchError("article URL is invalid") from exc
    if parts.scheme not in {"http", "https"} or not hostname:
        raise UnsafeFetchError("article URL must use HTTP(S)")
    if parts.username is not None or parts.password is not None:
        raise UnsafeFetchError("article URL must not contain credentials")
    if not _allowed_host(hostname, allowed_hosts):
        raise UnsafeFetchError("article URL host is not allowlisted")
    if port not in (None, 80, 443):
        raise UnsafeFetchError("article URL port is not allowed")
    return url


def _resolve_public_addresses(hostname: str) -> None:
    try:
        addresses = socket.getaddrinfo(hostname, None, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise UnsafeFetchError("article URL host could not be resolved") from exc
    if not addresses:
        raise UnsafeFetchError("article URL host has no address")
    for address in {item[4][0] for item in addresses}:
        try:
            parsed = ipaddress.ip_address(address)
        except ValueError as exc:
            raise UnsafeFetchError("article URL resolved to an invalid address") from exc
        if (
            parsed.is_private
            or parsed.is_loopback
            or parsed.is_link_local
            or parsed.is_reserved
            or parsed.is_multicast
            or parsed.is_unspecified
        ):
            raise UnsafeFetchError("article URL resolves to a non-public address")


def fetch_bounded_text(
    url: str,
    *,
    allowed_hosts: tuple[str, ...] = DEFAULT_ALLOWED_HOSTS,
    max_bytes: int = MAX_FETCH_BYTES,
    timeout: tuple[float, float] = (5.0, 15.0),
) -> str:
    """Fetch one allowlisted page without following redirects or unbounded reads."""
    validated = validate_fetch_url(url, allowed_hosts=allowed_hosts)
    _resolve_public_addresses(urlsplit(validated).hostname or "")
    try:
        response = requests.get(
            validated,
            timeout=timeout,
            allow_redirects=False,
            stream=True,
            headers={"Accept": "text/html,application/xhtml+xml;q=0.9,text/plain;q=0.8"},
        )
        if response.status_code in (301, 302, 303, 307, 308):
            raise UnsafeFetchError("article redirects are not allowed")
        response.raise_for_status()
        chunks: list[bytes] = []
        size = 0
        for chunk in response.iter_content(chunk_size=16 * 1024):
            if not chunk:
                continue
            size += len(chunk)
            if size > max_bytes:
                raise UnsafeFetchError("article exceeds the extraction size limit")
            chunks.append(chunk)
    except UnsafeFetchError:
        raise
    except requests.RequestException as exc:
        raise UnsafeFetchError("article fetch failed") from exc
    finally:
        response.close() if "response" in locals() else None
    return b"".join(chunks).decode("utf-8", errors="replace")
