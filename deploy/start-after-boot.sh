#!/usr/bin/env bash
# Run at boot (crontab @reboot). Docker may start before Tailscale has given the server its
# address; Caddy then cannot publish the site on it and stays down. This waits for the
# address (up to 10 minutes) and starts the containers again.
set -euo pipefail

REPO="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck source=/dev/null
source "$REPO/deploy/.env"

for _ in $(seq 1 120); do
    ip -4 -brief addr | grep -qw "$TAILSCALE_IP" && break
    sleep 5
done
docker compose -f "$REPO/deploy/compose.yaml" up -d
echo "$(date -u +%FT%TZ) started after boot"
