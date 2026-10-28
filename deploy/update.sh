#!/usr/bin/env bash
# Updates the server to the newest commit of the checked-out branch:
# pull, back up the run history, rebuild and restart, then check that the site answers.
set -euo pipefail

REPO="$(cd "$(dirname "$0")/.." && pwd)"
COMPOSE=(docker compose -f "$REPO/deploy/compose.yaml")
cd "$REPO"
# shellcheck source=/dev/null
source deploy/.env

git pull --ff-only
if "${COMPOSE[@]}" ps --status running --services | grep -qx app; then
    bash deploy/backup.sh  # a copy before every update
fi
"${COMPOSE[@]}" up -d --build --remove-orphans

for _ in $(seq 1 60); do
    [[ "$("${COMPOSE[@]}" ps app --format '{{.Health}}')" == healthy ]] && break
    sleep 2
done
health="$("${COMPOSE[@]}" ps app --format '{{.Health}}')"
code="$(curl -s -o /dev/null -m 10 -w '%{http_code}' "http://$TAILSCALE_IP:$PORT/" || true)"
# Old images of this project only; other projects on the server are left alone.
docker image prune -f --filter "label=com.docker.compose.project=backtest-or-nothing" >/dev/null

echo "version: $(git log --oneline -1)"
echo "app: $health; site without password: HTTP $code (expected 401)"
[[ "$health" == healthy && "$code" == 401 ]]
