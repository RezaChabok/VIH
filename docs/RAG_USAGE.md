# Lightweight local RAG: usage guide

This guide shows how to ingest one or more local articles into a private SQLite sidecar, select an automatic or manual resource profile, and retrieve cited excerpts. The current system is a lightweight lexical retriever, not an LLM answer generator.

## Requirements

- Python 3.10 or newer, run from the repository root.
- Installing VIH's pinned `requirements.txt` also installs the shared RAG core release from GitHub.
- SQLite with FTS5 enabled. The local shared package has no third-party runtime dependency, and no model download is needed.
- A local JSON file containing one article object or an array of article objects in the schema below. A Telegram attachment is not imported automatically; download it, then select it with the CLI.

Check the CLI and its options with:

```bash
python -m vih_rag.cli --help
```

## Safety and integration boundary

- The local CLI reads one JSON file explicitly selected by the user. It never fetches a URL or calls RapidAPI, OpenAI, Telegram, or another network service. GitHub Actions exports newly collected feed rows to an artifact and Telegram. If TAPRepo sync secrets are configured, a separate `sync` command posts new/changed rows to the central TAPRepo API; this does not use or alter the local sidecar.
- Data is stored in a separate SQLite sidecar selected with `--db`. The tool does not read or auto-select the app database configuration, and it refuses to initialize any pre-existing unmarked SQLite file (including an empty one). Choose a new dedicated path; do not pass `security_feed.db` or another configured application DB.
- The database parent must be current-user-owned and not group/world writable. New database files are created with mode `0600`; shared writable directories are rejected. Back up the sidecar separately if needed.
- The local RAG CLI is not called by `main.py` or the scraper pipeline. The daily workflow can call the bounded TAPRepo sync client after feed collection; the separate manual smoke workflow still runs synthetic offline tests only.
- `vih_rag.analyzer_bridge.analyze_search_results` is an optional Python API, not a CLI command or automatic integration. It requires a caller-injected provider; its tests use a mock and make no network calls.
- Article text is untrusted. The existing analyzer marks excerpts as untrusted evidence, validates its JSON output and supplied evidence IDs, and the bridge maps validated evidence IDs back to FTS5 citations. This does not independently verify every generated claim.

## Input JSON

The input can be one UTF-8 JSON object or a JSON array of such objects. Each article must have these fields:

```json
{
  "article_id": "advisory-2026-001",
  "title": "Authentication bypass in Example Gateway",
  "source": "Example Security Research",
  "url": "https://research.example.test/advisories/2026-001",
  "published_at": "2026-12-08T09:00:00Z",
  "text": "CVE-2026-12345 describes an authentication bypass in the example gateway."
}
```

`article_id` must match `[A-Za-z0-9._:-]{1,128}` so generated citations remain unambiguous. `published_at` is optional and may be an empty string. `article_id`, `title`, `source`, `url`, and non-empty `text` are required for every item. The URL must be HTTP(S), but is stored only as citation metadata; it is not fetched. Absolute per-article caps are 2 MiB, 100,000 whitespace-delimited tokens, 16,384 characters per token, and 512 chunks; the `compact` profile applies lower limits. Batch files are limited to 5,000 articles and 32 MiB before JSON parsing.

## Use

From the repository root, create a dedicated local sidecar and ingest one article:

```bash
python -m vih_rag.cli ingest \
  --db ~/.local/share/vih/rag.sqlite3 \
  --input ./article.json \
  --profile auto
```

The same command accepts the `vih-rag-feed.json` bundle downloaded from the **Daily Security Feed** run's Artifacts section or its Telegram attachment. It validates every item before ingestion; duplicate article IDs are updated safely. X posts include their available text. Medium entries include article text/description when the RapidAPI response supplies it; otherwise they fall back to the title and URL metadata.

Search the local corpus:

```bash
python -m vih_rag.cli search \
  --db ~/.local/share/vih/rag.sqlite3 \
  --query "CVE-2026-12345 authentication bypass" \
  --limit 5 \
  --profile auto
```

The result is JSON. Each hit includes the exact stored excerpt, article metadata, character offsets, chunker version, an FTS5 score, and a citation such as `[advisory-2026-001#chunk-1]`. Search requires every normalized query term to match, returns at most one best-ranked chunk per article, and allows limits from 1 up to the selected profile cap (5 for compact, 10 for balanced, 20 for performance). A query is limited to 512 characters and 40 searchable terms. Query terms are parameterized/literalized; FTS operators in user input are not executed as query syntax. The command output includes the selected profile name.

`auto` is the default, so `--profile auto` can be omitted. To force a lower resource budget, use the same explicit profile for each command; for example, change the ingest and search commands above to `--profile compact`. Choose `balanced` or `performance` only when the device has enough available memory for that larger budget. A manual selection overrides detection.

Example compact override for a low-resource device:

```bash
python -m vih_rag.cli ingest --db ~/.local/share/vih/rag.sqlite3 --input ./article.json --profile compact
python -m vih_rag.cli search --db ~/.local/share/vih/rag.sqlite3 --query "authentication bypass" --limit 5 --profile compact
```

Rebuild the derived FTS5 index from the canonical article/chunk tables:

```bash
python -m vih_rag.cli rebuild --db ~/.local/share/vih/rag.sqlite3
```

Use `python -m vih_rag.cli --help` or `python -m vih_rag.cli search --help` for command options. The CLI requires a persistent file path and rejects `--db :memory:` because each command exits after use. SQLite must be built with FTS5 support.

## Optional Python retrieval-to-analyzer bridge

The CLI remains retrieval-only and has no `analyze` subcommand. A caller that wants to test the connection can explicitly call `vih_rag.analyzer_bridge.analyze_search_results` with an open local store and an injected provider. The function performs local FTS5 search, then one analyzer call per returned hit; `limit` therefore also bounds the number of provider calls. No hit means no provider call.

For each hit, the existing analyzer receives its title, source, publication date, and retrieved excerpt (split into bounded pieces if needed). The local query, article URL, and article ID are not included in the analyzer prompt. The query selects evidence but is not a question-answering instruction; this path produces the existing article-digest schema. The analyzer rejects evidence IDs it was not given, and the bridge maps accepted IDs to the exact citation such as `[article-id#chunk-1]`. It does not store analysis or send messages. This is citation-ID validation, not independent verification of every summary statement.

Offline example using a mock provider (assuming the local sidecar already contains the cited CVE):

```python
from unittest.mock import Mock
from vih_rag.analyzer_bridge import analyze_search_results
from vih_rag.store import LocalRAGStore

mock_provider = Mock()
mock_provider.generate_json.return_value = {
    "language": "en",
    "summary_fa": "این هشدار دربارهٔ یک آسیب‌پذیری است.",
    "topic_tags": ["security"],
    "cve_ids": ["CVE-2026-12345"],
    "products": [],
    "evidence": ["e1"],
    "confidence": "medium",
    "limitations": [],
}
with LocalRAGStore("~/.local/share/vih/rag.sqlite3", profile="compact") as store:
    report = analyze_search_results(
        store, "CVE-2026-12345 authentication bypass", mock_provider, "mock-model", limit=1
    )
print(report["results"][0]["analysis"]["evidence"])
```

This test path uses no SIWC login, HTTP request, RapidAPI, OpenAI, Telegram, scheduler, or application database. The function accepts a provider by dependency injection, so a caller must not substitute a live provider without separately authorizing that operation. The repository does not instantiate a real provider from this bridge or connect it to `main.py`.

## Resource-adaptive profiles

Every command (`ingest`, `search`, and `rebuild`) accepts `--profile auto|compact|balanced|performance`. `auto` is the default and reads available RAM and the logical CPU count using the Python standard library. If memory detection is unavailable, it selects `compact`.

Automatic selection follows these rules:

- `compact`: available RAM is below 2 GiB, or the machine has at most 2 logical CPUs, or RAM is unknown.
- `balanced`: compact does not apply, and available RAM is below 8 GiB or the machine has fewer than 4 logical CPUs.
- `performance`: at least 8 GiB available and at least 4 logical CPUs.

| Profile | SQLite page cache | Per-article ingestion caps | Maximum search results |
| --- | ---: | --- | ---: |
| `compact` | 1 MiB | 512 KiB, 25,000 words, 128 chunks | 5 |
| `balanced` | 8 MiB | 2 MiB, 100,000 words, 512 chunks | 10 |
| `performance` | 32 MiB | 2 MiB, 100,000 words, 512 chunks | 20 |

All profiles use the same local FTS5 retrieval; `performance` does not enable embeddings or an LLM. They only change the SQLite page-cache budget, ingestion caps, and search-result cap. Use an explicit profile to override detection. Auto-detection does not read container cgroup quotas, so set `--profile` manually inside a memory- or CPU-limited container.

## GitHub Actions smoke test

The daily workflow can sync records to TAPRepo when the VIH repository has these Actions secrets:

- `TAPREPO_BASE_URL`: the HTTPS origin of the TAPRepo deployment.
- `TAPREPO_VIH_INGEST_TOKEN`: the same private token configured as `VIH_INGEST_TOKEN` on TAPRepo.

The client sends no more than four articles and 1 MiB of text per batch. It records an article hash only after all batches succeed, so the next run retries safely after a partial network failure. TAPRepo's `article_id` upsert makes retries idempotent. Medium body text is stored only when it is returned by the configured API; otherwise only the title is indexed.

The optional `.github/workflows/rag_smoke.yml` workflow is manual-only (`workflow_dispatch`). After it is committed to the repository's default branch, use Actions → RAG Offline Smoke Test → Run workflow. It runs the synthetic local ingest/search tests against temporary SQLite databases; it does not read a private corpus, access API secrets, contact external services, persist a database, or affect the daily feed. This validates the code on a GitHub-hosted runner, not an actual production RAG corpus.

## Retrieval behavior and limitations

- Retrieval normalization, chunking, safe FTS5 query construction, and optional lexical/dense rank fusion come from the shared [`shared-rag-core` package](https://github.com/RezaChabok/shared-rag-core). VIH and TAPRepo retain separate databases and project-specific access/citation adapters; VIH chunks articles while TAPRepo currently indexes each current revision as one document. A new local project can connect by installing that package and supplying its own retrieval callbacks.
- SQLite FTS5/BM25 remains the default. Dense search, vector storage, model weights, and reranking stay optional until measured against a representative corpus; see the shared core README for the adapter contract.

- The first index is lexical FTS5 with BM25 ranking across title, source, URL, publication date, and chunk text. It is not dense or hybrid retrieval.
- `--profile auto` (default) checks available RAM and logical CPU count; unknown or constrained resources select `compact`. See the table above for exact thresholds and caps. The selected profile name is included in command output.
- Persian/Arabic normalization maps Arabic yeh/kaf variants to Persian forms and treats ZWNJ as a searchable boundary. The original source text is retained and returned unchanged for citations.
- Chunking uses 400 whitespace-delimited tokens with 60-token overlap and exact character offsets. These are not model tokenizer tokens; paragraph/code-block-aware chunking remains future work.
- Ingesting the same article ID and identical record is idempotent. Re-ingesting that ID with changed content or metadata atomically replaces its current chunks and FTS rows. Chunk citation IDs are positional in the current index, not immutable historical IDs; for archival references, retain the returned excerpt, URL, and offsets with the citation.
- A seven-query synthetic Persian/English FTS5 smoke evaluation is documented in `docs/RAG_QUALITY.md`; it is not a representative corpus benchmark.
- The VIH CLI still has no automatic source fetching, trust-tier/date filters, embeddings, vector index, dense retrieval, generated question-answering response, sentence-level citation verification, or background processing. The shared package contains optional RRF helpers, but the VIH CLI does not enable them. An optional per-hit article analyzer bridge is documented above, but is not exposed as a CLI command or connected to the feed.
- No database migration or connection to the existing app database is performed.

## Offline tests

Run the repository suite without making live API calls:

```bash
python -m unittest discover -s tests -v
```

The RAG tests use temporary SQLite files and local fixtures only.
