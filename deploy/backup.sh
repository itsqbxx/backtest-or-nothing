#!/usr/bin/env bash
# Copies the run history (data/runs.sqlite3 in the app volume) to
# ~/backups/backtest-or-nothing/runs-<UTC time>.sqlite3.gz, outside Docker.
# SQLite's online backup gives a consistent copy even while the app writes, and the copy is
# checked with PRAGMA integrity_check. Old copies are never deleted.
set -euo pipefail

REPO="$(cd "$(dirname "$0")/.." && pwd)"
DEST="$HOME/backups/backtest-or-nothing"
COMPOSE=(docker compose -f "$REPO/deploy/compose.yaml")

umask 077
mkdir -p "$DEST"
name="runs-$(date -u +%Y-%m-%dT%H%M%SZ).sqlite3"

"${COMPOSE[@]}" exec -T app python - <<'PY'
import os, sqlite3
target = "/tmp/backup.sqlite3"
if os.path.exists(target):
    os.remove(target)
source = sqlite3.connect("data/runs.sqlite3")
copy = sqlite3.connect(target)
source.backup(copy)
source.close()
check = copy.execute("PRAGMA integrity_check").fetchone()[0]
count = copy.execute("SELECT count(*) FROM runs").fetchone()[0]
copy.close()
if check != "ok":
    raise SystemExit(f"integrity check failed: {check}")
print(f"{count} runs")
PY
if ! output="$("${COMPOSE[@]}" cp app:/tmp/backup.sqlite3 "$DEST/$name" 2>&1)"; then
    echo "$output" >&2
    exit 1
fi
"${COMPOSE[@]}" exec -T app rm /tmp/backup.sqlite3 </dev/null
gzip "$DEST/$name"
chmod 600 "$DEST/$name.gz"  # docker compose cp ignores the umask
echo "$(date -u +%FT%TZ) backup $DEST/$name.gz ($(du -h "$DEST/$name.gz" | cut -f1))"
