#!/usr/bin/env bash
set -euo pipefail
umask 077

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
state="${VIH_STATE_DIR:-$HOME/.local/share/vih}"
python="$root/.venv/bin/python"
cd "$state"
exec 9>.feed.lock
flock -n 9 || { echo "VIH is already running"; exit 1; }

set -a
. ./providers.env
. ./database.env
if [[ -f ./network.env ]]; then
    . ./network.env
fi
set +a
export PYTHONPATH="$root"
export FEED_STATE_PATH="$state/.vih-feed-state.json"
export VIH_TELEGRAM_OUTBOX=1
export VIH_DELIVERY_OUTBOX=0

if [[ "${1:-}" == "--check" ]]; then
    "$python" - <<'PY'
import os

import requests

from database import engine

if engine.dialect.name not in ("mysql", "mariadb"):
    raise SystemExit("VIH must select the configured MySQL database")
with engine.connect() as db:
    if db.exec_driver_sql("SELECT 1").scalar_one() != 1:
        raise SystemExit("MySQL connection check failed")

for name in ("RAPIDAPI_KEY", "RAPIDAPI_KEY_MEDIUM", "TELEGRAM_BOT1_TOKEN",
             "TELEGRAM_BOT2_TOKEN", "TELEGRAM_CHAT_ID", "TAPREPO_BASE_URL",
             "TAPREPO_VIH_INGEST_TOKEN"):
    if not os.getenv(name):
        raise SystemExit(f"Configuration missing: {name}")

for host in ("twitter-api45.p.rapidapi.com", "medium2.p.rapidapi.com",
             "api.telegram.org", "taprepo.pythonanywhere.com"):
    response = requests.head(f"https://{host}/", timeout=10, allow_redirects=False)
    if response.status_code not in (200, 301, 302, 307, 308, 401, 404, 405):
        raise SystemExit(f"HTTP probe failed for {host}: {response.status_code}")
    print(f"{host}: reachable, HTTP {response.status_code}")
print("MySQL is ready")
PY
    "$python" -m delivery --inspect-telegram
    exit 0
fi

before="$(mktemp "$state/feed-before.XXXXXX")"
trap 'rm -f -- "$before"' EXIT
"$python" -m database
"$python" -m vih_rag.export_feed snapshot --output "$before"

feed_status=0
"$python" -m main || feed_status=$?
export_status=0
"$python" -m vih_rag.export_feed export --snapshot-before "$before" --output vih-rag-feed.json ||
    export_status=$?
sync_status=0
"$python" -m vih_rag.export_feed sync --state .vih-rag-sync-state.json || sync_status=$?
telegram_status=0
"$python" -m delivery --telegram-only || telegram_status=$?
if [[ "$export_status" == 0 ]] && "$python" -c 'import json,sys; sys.exit(not json.load(open("vih-rag-feed.json")))'; then
    "$python" -m vih_rag.export_feed send --input vih-rag-feed.json || telegram_status=$?
fi
printf 'VIH completed: feed=%s export=%s sync=%s telegram=%s\n' \
    "$feed_status" "$export_status" "$sync_status" "$telegram_status"
[[ ( "$feed_status" == 0 || "$feed_status" == 2 ) && "$export_status" == 0 &&
   "$sync_status" == 0 && "$telegram_status" == 0 ]]
