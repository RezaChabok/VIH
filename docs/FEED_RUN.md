# Feed run limits and completion status

The existing scheduled feed remains separate from the offline RAG sidecar. Feed-run status describes the Twitter/Medium collection and delivery path only; it does not ingest RAG articles or call an AI analyzer.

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

The workflow serializes runs per Git ref. It restores the prior feed database/state before the run and saves only when both the emitted status and step exit outcome agree: `complete` plus a successful step, or `partial` plus the expected nonzero partial exit. A status/exit mismatch fails the job and saves no complete snapshot; `failed` runs do not save. Newly stored feed rows are exported as a JSON bundle for artifact download and Telegram delivery; RAG's separate SQLite sidecar is not part of this cache path and still requires explicit local ingestion.

## Verification boundary

The implementation is exercised with mocked HTTP responses, synthetic scraper outcomes, a controllable clock, and temporary state/output files. Tests do not call RapidAPI or Telegram. The scheduled workflow was not dispatched as part of this change.
