# VIH - Vulnerability Intelligence Hub

An automated OSINT bot that collects security-related tweets and Medium
articles, stores them in a SQLAlchemy-backed database to avoid duplicates,
and delivers fresh findings directly to your Telegram channel via two
specialized bots. The repository includes a GitHub Actions workflow configured
for scheduled runs; remote activation has not been verified. VIH is designed as
a central **hub** for vulnerability intelligence.

## ✨ Features

- **Multi‑source collection** – Twitter (via RapidAPI) and Medium (via
  RapidAPI article search + info endpoints)
- **Smart deduplication** – SQLAlchemy with SQLite by default, PostgreSQL in
  Docker Compose, and best-effort GitHub Actions cache snapshots
- **Dual Telegram bots** – One bot for Twitter, another for Medium, both
  sending to the same chat
- **Scheduled deployment** – production execution is registered as a daily
  PythonAnywhere task at 06:00 UTC; the GitHub Actions daily workflow is kept
  disabled to avoid duplicate collection.
- **Resilient architecture** – Multi‑method extraction for Twitter, two‑step
  lookup for Medium, automatic fallbacks, and comprehensive error handling
- **Easy local development** – Docker Compose for a quick start, or run
  directly with Python

## 🧱 Project Structure

```
VIH/
├── main.py                    # Entry point – orchestrates all scrapers
├── config.py                  # Loads environment variables via decouple
├── database.py                # SQLAlchemy models and session factory
├── scrapers/
│   ├── twitter_scraper.py     # Twitter API via RapidAPI
│   └── medium_scraper.py      # Medium search + article info via RapidAPI
├── bot/
│   └── telegram_bot.py        # Synchronous Telegram Bot (requests‑based)
├── docker-compose.yml         # For local runs
├── Dockerfile
├── requirements.txt
├── .env.example               # Template for required environment variables
├── .github/workflows/
│   └── daily_security_feed.yml
├── vih_rag/                    # Local-only FTS5 retrieval MVP
├── vih_ai/                     # Explicitly gated SIWC analysis PoC
├── tests/
│   ├── test_regressions.py
│   └── test_rag_*.py
└── docs/
    └── RAG_USAGE.md
```

## ⚙️ How It Works

1. **Collect** – `main.py` iterates over a curated list of security keywords
   (e.g., "SQL Injection", "OWASP", "CVE", "bug bounty").
2. **Scrape** –
   * `twitter_scraper.py` calls the RapidAPI Twitter endpoint and
     parses the JSON response with multi‑key extraction.
   * `medium_scraper.py` first searches for article IDs, then fetches
     full article details (title + URL) for each ID.
3. **Deduplicate** – Before storing, the hub checks the configured database.
   GitHub Actions restores the latest matching SQLite cache snapshot and saves
   a new run-specific snapshot after success; this is best-effort, not durable.
4. **Notify** – New tweets are sent via `TELEGRAM_BOT1_TOKEN`, new Medium
   posts via `TELEGRAM_BOT2_TOKEN`, both to the same chat ID.

## 🛠️ Tech Stack

- **Runtime:** Python 3.10+
- **HTTP:** `requests`
- **Database:** SQLAlchemy; SQLite is the default and PostgreSQL is used by
  Docker Compose.
- **Telegram:** `requests`‑based synchronous bot (no async overhead)
- **Configuration:** `python-decouple` (secrets never committed)
- **CI/CD:** GitHub Actions workflow is configured with a daily schedule; remote activation is unverified
- **Local dev:** Docker Compose

## 🔧 Quick Start (Local)

1. **Clone the repository**

   ```bash
   git clone https://github.com/RezaChabok/VIH.git
   cd VIH
   ```

2. **Set up environment variables**

   ```bash
   cp .env.example .env
   # Edit .env with both Telegram tokens, both RapidAPI keys, the chat ID,
   # and a strong DB_PASSWORD
   ```

3. **Run with Docker Compose**

   ```bash
   docker-compose up --build
   ```

   Or run directly:

   ```bash
   pip install -r requirements-lock.txt
   python main.py
   ```

   The hub will execute once. For local scheduling, use `cron` or
   `systemd timers`.

## 🧪 Tests

Run the regression suite with:

```bash
python -m unittest discover -s tests -v
```

## Optional local RAG retrieval

A standalone SQLite FTS5 retrieval MVP is available as `python -m vih_rag.cli`. It ingests a user-selected JSON article or bundle into a dedicated sidecar path and returns exact excerpts with citations. It auto-selects compact, balanced, or performance resource budgets, with a manual `--profile` override. The daily workflow still exports new feed entries as a `vih-rag-feed.json` artifact and sends it to Telegram. When configured, it also upserts all new or changed VIH records to TAPRepo's central RAG API; sync state is cached only after all batches succeed. The local sidecar CLI remains available for offline use. A separate manual-only GitHub Actions smoke workflow runs synthetic offline RAG tests; see `docs/RAG_USAGE.md`.

VIH and TAPRepo install the same pinned `shared-rag-core` release directly from GitHub with their normal dependency installation. A new project can use that dependency too; see the [shared core repository](https://github.com/RezaChabok/shared-rag-core) for its API and adapter contract.

## Optional Pentest Workbench dashboard

The TAPRepo dashboard can serve VIH's feed and RAG from its own SQLite database. The daily workflow writes through `POST /api/v1/vih/ingest/` with a dedicated token; TAPRepo chunks, indexes, and upserts records centrally. The scraper and Telegram code remain in VIH. `VIH_DATABASE_URL` and `VIH_RAG_DB_PATH` are optional read-only adapters for local development only. Authenticated agent read endpoints are under `/api/v1/vih/`; see TAPRepo's `docs/architecture/VIH_DASHBOARD_INTEGRATION.md` for setup.

## Optional SIWC analysis

A one-item local analysis command exists in `vih_ai.cli`; it requires a local JSON file, an exact model ID, `--confirm-live`, and typing `ANALYZE`. It is not called by `main.py` or the daily GitHub Actions workflow and does not write to the database or Telegram. See `docs/SIWC_SETUP.md` for the consent and usage gates.

## ☁️ Scheduled Workflow Configuration (GitHub Actions)

The checked-in `.github/workflows/daily_security_feed.yml` configures a daily
run at 6:00 UTC. This local file does not establish whether GitHub Actions is
enabled or what the remote workflow's current status is. When enabled, this
workflow runs the existing RapidAPI/Telegram pipeline and exports new feed
entries to the `vih-rag-feed` artifact and configured Telegram chat. If
`TAPREPO_BASE_URL` and `TAPREPO_VIH_INGEST_TOKEN` are configured as Actions
secrets, it also syncs new/changed articles to the central TAPRepo RAG API. It
does not invoke the optional SIWC `analyze` command.

### Daily RapidAPI allowances

The daily job distributes 1,000 Twitter API and 150 Medium calls over 31 UTC
dates. Each day allows 32–33 Twitter calls and 4–5 Medium calls, including
article details. Unused slots expire. A 429 or a zero remaining request header
stops that provider for the UTC day. The other provider can continue. A
quota-only stop returns `limited` with exit code 0 and permits export and sync.

GitHub Actions caches `.vih-quota.json` separately from feed data, including on
feed failures. A cache eviction, cancellation before save, or a separate local
run can lose shared accounting. Other clients consume the same subscription
outside this counter. Keep the workflow serialized. The optional repository
variables `MEDIUM_RESUME_ON` and `TWITTER_RESUME_ON` set the first allowed
UTC date (YYYY-MM-DD). The workflow defaults reflect the December 2026
exhaustion and are one-time holds. Set them to the verified renewal dates
if they differ. Local runs use the corresponding environment variables.

**If you enable this workflow**, configure these secrets in your GitHub repository
(`Settings > Secrets and variables > Actions`):

| Secret Name              | Description                                      |
|--------------------------|--------------------------------------------------|
| `TELEGRAM_BOT1_TOKEN`    | Token of the first Telegram bot (Twitter feed)   |
| `TELEGRAM_BOT2_TOKEN`    | Token of the second Telegram bot (Medium feed)   |
| `TELEGRAM_CHAT_ID`       | Numerical chat ID to send messages to            |
| `RAPIDAPI_KEY`           | RapidAPI key for Twitter API                     |
| `RAPIDAPI_KEY_MEDIUM`    | RapidAPI key for Medium API                      |

For durable deduplication across GitHub-hosted runners, configure the optional
`VIH_DATABASE_URL` Actions secret with a PostgreSQL connection string. Without
it, the workflow falls back to a best-effort SQLite cache; cache eviction can
make old feed items appear new again. For a PythonAnywhere PostgreSQL database,
the workflow can open an SSH tunnel when these additional Actions secrets are
configured: `PYTHONANYWHERE_SSH_HOST`, `PYTHONANYWHERE_SSH_USERNAME`,
`PYTHONANYWHERE_SSH_PRIVATE_KEY`, `PYTHONANYWHERE_SSH_KNOWN_HOSTS`, and
`PYTHONANYWHERE_POSTGRES_HOST`. In that setup, `VIH_DATABASE_URL` must point to
`127.0.0.1:15432`. Never commit database credentials or private keys.

When it runs, the workflow restores the latest matching SQLite snapshot and feed cursor before execution, then saves successful snapshots under unique cache keys. These caches are best-effort. The TAPRepo sync cursor is independent and only advances after the central API confirms every batch. For reliable long-term feed deduplication, configure `DATABASE_URL` to point to a persistent database; the central TAPRepo corpus itself is stored in its own SQLite file.

## 📊 Database Schema

Two tables keep the hub's memory:

| Table     | Primary Key       | Fields                        | Purpose                         |
|-----------|-------------------|-------------------------------|---------------------------------|
| `tweets`  | `id` (BigInteger) | `id`, `text`                  | Stores seen tweet IDs and text  |
| `posts`   | `link` (String)   | `link`, `title`               | Stores seen Medium article URLs |

## 🧪 Resilience Features

- **Twitter:** Structured JSON parsing with multiple possible key names
  (`tweet_id`, `id_str`, `full_text`, etc.) plus recursive search as
  a last resort.
- **Medium:** Two‑step RapidAPI flow (search → article info) completely
  bypasses Cloudflare and RSS parsing issues.
- **Database:** SQLite is the lightweight default, while Docker Compose uses
  PostgreSQL. GitHub Actions cache snapshots are best-effort and may be evicted;
  use a persistent PostgreSQL service for durable cross-run deduplication.
- **Error handling:** Every scraper and database operation is wrapped in
  try/except, so a single failure never stops the whole hub.

## 📄 License

[MIT](https://choosealicense.com/licenses/mit/)

---

Built with ❤️ by [Reza Chabok](https://github.com/RezaChabok) – because
staying ahead of attackers requires your own intelligence hub.

### Durable delivery mode

Once the TAPRepo receiver supports ordered events and `VIH_DATABASE_URL`
points to persistent PostgreSQL, set the repository variable
`VIH_DELIVERY_OUTBOX=1`. The workflow migrates the database first and records
each collected item and its delivery rows in one transaction. The regular
SQLite cache path retains the existing delivery behavior.

The serialized job drains TAPRepo and Telegram independently. Each confirmed
delivery is committed immediately. Temporary failures remain pending with an
increasing retry delay. Permanently rejected TAPRepo records stay in
`feed_delivery` with a rejection timestamp for inspection. TAPRepo retries
reuse the same sequence. Telegram can repeat a notification if it received
the message before a connection interruption. Keep the same persistent
database and sequence history when restoring the queue.
