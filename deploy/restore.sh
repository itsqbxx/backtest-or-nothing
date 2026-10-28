#!/usr/bin/env bash
# Replaces the run history with a copy made by backup.sh:
#   bash deploy/restore.sh ~/backups/backtest-or-nothing/runs-<UTC time>.sqlite3.gz
# The current history is backed up first, so a restore can itself be undone. The copy is
# written into the live database with SQLite's backup API, as the app user, so the file
# keeps its owner and the app keeps running.
set -euo pipefail

REPO="$(cd "$(dirname "$0")/.." && pwd)"
COMPOSE=(docker compose -f "$REPO/deploy/compose.yaml")
source_file="${1:?usage: bash deploy/restore.sh <backup .sqlite3.gz>}"
[[ -f "$source_file" ]] || { echo "no such file: $source_file" >&2; exit 1; }

bash "$REPO/deploy/backup.sh" </dev/null

tmp="$(mktemp)"
trap 'rm -f "$tmp"' EXIT
gunzip -c "$source_file" > "$tmp"
chmod 644 "$tmp"  # docker compose cp keeps the mode; the app user must be able to read it
if ! output="$("${COMPOSE[@]}" cp "$tmp" app:/tmp/restore.sqlite3 2>&1)"; then
    echo "$output" >&2
    exit 1
fi

status=0
"${COMPOSE[@]}" exec -T app python - <<'PY' || status=$?
import sqlite3
backup = sqlite3.connect("file:/tmp/restore.sqlite3?mode=ro", uri=True)
check = backup.execute("PRAGMA integrity_check").fetchone()[0]
if check != "ok":
    raise SystemExit(f"the copy is damaged, nothing restored: {check}")
count = backup.execute("SELECT count(*) FROM runs").fetchone()[0]
live = sqlite3.connect("data/runs.sqlite3")
backup.backup(live)
live.close()
backup.close()
print(f"restored {count} runs")
PY
"${COMPOSE[@]}" exec -T -u root app rm /tmp/restore.sqlite3 </dev/null
exit "$status"
