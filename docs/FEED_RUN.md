# Feed run limits and completion status

The scheduled feed remains separate from the offline RAG sidecar. Feed-run status describes the Twitter/Medium collection and delivery path only; it does not call an AI analyzer. A separate post-feed sync step may send records to TAPRepo when its HTTPS endpoint and dedicated token are configured.

## Run budget

`feed_control.py` defines the per-run limits:

- At most 200 outbound RapidAPI requests total, shared by Twitter and Medium. An attempted request consumes one slot, including a request that later fails.
- At most 15 minutes (900 seconds) of feed execution time. The runner checks the deadline before source work, after source work, before requests and per-item deliveries, and during inter-item waits.
- At most 15 seconds per HTTP request, reduced to the remaining feed time when less remains.

A Medium keyword search consumes one request, and each of up to five article-detail lookups consumes one more. Twitter consumes one request per keyword. The 200-request counter covers RapidAPI only; the existing per-item Telegram sends are not included in that count, but the cooperative deadline is checked before starting each new per-item delivery. No request in this path is made by the RAG or offline analyzer bridge.

The GitHub Actions job retains its 20-minute job timeout as an outer backstop, which includes checkout, dependency installation, regression tests, and feed execution. Requests' per-call timeout is not a strict process-wide cancellation primitive for every possible slow streaming response; the internal deadline stops new work at budget boundaries, while the Actions job timeout remains the hard hosted-runner guard.

## Status meanings

Each scraper returns an explicit success/failure result. A successful response with no matching articles or tweets counts as a successful source operation; HTTP, processing, database, or Telegram-delivery errors count as failures.

- `complete`: every keyword completed through both sources without a recorded failure. The run emits the existing completion message and is eligible for the complete database snapshot.
- `partial`: some source operations succeeded, but at least one failed or the request/time budget stopped the run. No completion message is sent. The run records the next keyword cursor and may save a checkpoint explicitly labelled `partial`; the workflow still ends in failure so partial execution is visible as such.
- `failed`: no source operation succeeded. No complete or partial database snapshot is saved, and the workflow fails.

The local state file defaults to `.vih-feed-state.json` (override with `FEED_STATE_PATH`). It records the run status, request count, number of completed keywords, failures, and next keyword index. The file is ignored by Git. A partial checkpoint includes that status file, so a restored checkpoint is not represented as a successful run. GitHub Actions cache remains an evictable, immutable snapshot mechanism—not durable database storage.

The workflow serializes all feed runs. If `VIH_DATABASE_URL` is configured, the feed database is persistent and is not placed in Actions Cache; otherwise SQLite is restored/saved as a best-effort fallback and an eviction can cause old items to look new. The keyword cursor and TAPRepo sync state use separate Actions caches. New rows are exported as a JSON artifact and sent to Telegram. When TAPRepo sync secrets are present, new or changed records are also sent in bounded batches; the sync hash state advances only after every batch succeeds, making partial retries idempotent.

### Moving the feed to PostgreSQL

Run **Verify PostgreSQL feed migration** in `rehearse` mode with the latest SQLite
cache key. It restores the exact snapshot and checks all tweets, posts, and delivery
receipts against a temporary PostgreSQL database on the runner.

Set `VIH_POSTGRES_STAGING_URL` to the authorized, dedicated PostgreSQL database
reachable by the runner and run the same workflow in `stage` mode. Use the latest
snapshot key and complete the cutover before another feed run changes the SQLite
snapshot. The importer verifies every row and refuses to overwrite differing data.
Only after the staged copy is verified, set `VIH_DATABASE_URL` to that destination
and verify that the next feed run selects the persistent backend and passes its
connection check. Local copies can be imported with `python -m import_feed_snapshot
snapshot.sqlite3` using `DATABASE_URL` for the destination.

## Verification boundary

The implementation is exercised with mocked HTTP responses, synthetic scraper outcomes, a controllable clock, and temporary state/output files. Tests do not call RapidAPI or Telegram. The scheduled workflow was not dispatched as part of this change.
