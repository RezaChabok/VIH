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
- **Scheduled workflow configured** – the checked-in workflow defines a daily
  run at 6:00 UTC; whether the remote workflow is enabled has not been verified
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
   pip install -r requirements.txt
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

A standalone SQLite FTS5 retrieval MVP is available as `python -m vih_rag.cli`. It ingests a user-selected JSON article or bundle into a dedicated sidecar path and returns exact excerpts with citations. It auto-selects compact, balanced, or performance resource budgets, with a manual `--profile` override. The daily workflow exports only newly collected feed entries as a downloadable `vih-rag-feed.json` artifact and sends the bundle to the configured Telegram chat; local RAG ingestion remains an explicit action. A separate manual-only GitHub Actions smoke workflow runs synthetic offline RAG tests; see `docs/RAG_USAGE.md`.

VIH and TAPRepo install the same pinned `shared-rag-core` release directly from GitHub with their normal dependency installation. A new project can use that dependency too; see the [shared core repository](https://github.com/RezaChabok/shared-rag-core) for its API and adapter contract.

## Optional Pentest Workbench dashboard

The TAPRepo dashboard can display VIH's existing feed and local FTS5 RAG sidecar as a separate, read-only module. It does not import or run VIH's scraper, Telegram, or AI provider code. To connect it, configure the TAPRepo `API/.env` with `VIH_DATABASE_URL` for this project's SQLite database or PostgreSQL connection, and optionally `VIH_RAG_DB_PATH` for the existing local RAG SQLite file. The dashboard reads both stores without initializing or migrating them. PostgreSQL connections require the TAPRepo `vih-postgres` extra and a read-only database role. Authenticated read endpoints are under `/api/v1/vih/`; see TAPRepo's `docs/architecture/VIH_DASHBOARD_INTEGRATION.md` for the API contract.

## Optional SIWC analysis

A one-item local analysis command exists in `vih_ai.cli`; it requires a local JSON file, an exact model ID, `--confirm-live`, and typing `ANALYZE`. It is not called by `main.py` or the daily GitHub Actions workflow and does not write to the database or Telegram. See `docs/SIWC_SETUP.md` for the consent and usage gates.

## ☁️ Scheduled Workflow Configuration (GitHub Actions)

The checked-in `.github/workflows/daily_security_feed.yml` configures a daily
run at 6:00 UTC. This local file does not establish whether GitHub Actions is
enabled or what the remote workflow's current status is. When enabled, this
workflow runs the existing RapidAPI/Telegram pipeline and exports new feed
entries to the `vih-rag-feed` artifact and configured Telegram chat; it does not
invoke the optional SIWC `analyze` command or write to the local RAG database.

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

When it runs, the workflow is configured to restore the latest matching SQLite snapshot before execution and save each successful run under a unique cache key. This avoids reusing an immutable key, but GitHub Actions cache is still best-effort state storage, not a durable database. For reliable long-term deduplication, configure `DATABASE_URL` to point to a persistent PostgreSQL service.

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
