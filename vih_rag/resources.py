"""Dependency-free resource profiling for the local RAG retriever."""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from pathlib import Path

MIB = 1024 * 1024
GIB = 1024 * MIB
PROFILE_NAMES = ("auto", "compact", "balanced", "performance")


@dataclass(frozen=True)
class ResourceProfile:
    name: str
    available_memory_bytes: int | None
    logical_cpus: int
    sqlite_cache_kib: int
    max_article_bytes: int
    max_article_words: int
    max_chunks_per_article: int
    max_search_results: int


_PROFILE_LIMITS = {
    "compact": {
        "sqlite_cache_kib": 1024,
        "max_article_bytes": 512 * 1024,
        "max_article_words": 25_000,
        "max_chunks_per_article": 128,
        "max_search_results": 5,
    },
    "balanced": {
        "sqlite_cache_kib": 8192,
        "max_article_bytes": 2 * MIB,
        "max_article_words": 100_000,
        "max_chunks_per_article": 512,
        "max_search_results": 10,
    },
    "performance": {
        "sqlite_cache_kib": 32 * 1024,
        "max_article_bytes": 2 * MIB,
        "max_article_words": 100_000,
        "max_chunks_per_article": 512,
        "max_search_results": 20,
    },
}


def select_profile_name(available_memory_bytes: int | None, logical_cpus: int | None) -> str:
    """Select conservative FTS5 resource budgets from available RAM and CPU count."""
    cpus = logical_cpus if isinstance(logical_cpus, int) and not isinstance(logical_cpus, bool) else 1
    cpus = max(cpus, 1)
    if (
        available_memory_bytes is None
        or isinstance(available_memory_bytes, bool)
        or not isinstance(available_memory_bytes, int)
        or available_memory_bytes < 2 * GIB
        or cpus <= 2
    ):
        return "compact"
    if available_memory_bytes < 8 * GIB or cpus < 4:
        return "balanced"
    return "performance"


def detect_available_memory_bytes() -> int | None:
    """Return currently available RAM where the platform exposes it."""
    if sys.platform.startswith("linux"):
        try:
            for line in Path("/proc/meminfo").read_text(encoding="ascii").splitlines():
                if line.startswith("MemAvailable:"):
                    return int(line.split()[1]) * 1024
        except (OSError, ValueError, IndexError):
            pass

    try:
        pages = os.sysconf("SC_AVPHYS_PAGES")
        page_size = os.sysconf("SC_PAGE_SIZE")
        if pages > 0 and page_size > 0:
            return int(pages * page_size)
    except (AttributeError, OSError, ValueError):
        pass

    if os.name == "nt":
        try:
            import ctypes

            class MemoryStatus(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            status = MemoryStatus()
            status.dwLength = ctypes.sizeof(status)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                return int(status.ullAvailPhys)
        except (AttributeError, OSError, TypeError):
            pass
    return None


def resolve_resource_profile(requested: str = "auto") -> ResourceProfile:
    """Resolve `auto` or an explicit profile without installing any dependencies."""
    if requested not in PROFILE_NAMES:
        raise ValueError(f"Unknown resource profile: {requested}")
    available_memory = detect_available_memory_bytes()
    logical_cpus = os.cpu_count() or 1
    name = (
        select_profile_name(available_memory, logical_cpus)
        if requested == "auto"
        else requested
    )
    return ResourceProfile(
        name=name,
        available_memory_bytes=available_memory,
        logical_cpus=logical_cpus,
        **_PROFILE_LIMITS[name],
    )
