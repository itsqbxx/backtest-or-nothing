#!/usr/bin/env bash
# Asks for the secrets and writes them outside the repository, readable only by this user:
#   ~/.config/backtest-or-nothing/app.env    DEEPSEEK_API_KEY
#   ~/.config/backtest-or-nothing/caddy.env  site user name and password hash (bcrypt)
# Nothing typed here is echoed, passed as a command argument or stored in shell history.
# Run it again to change the password or the key.
set -euo pipefail

CADDY_IMAGE="caddy:2.11.7-alpine"
DIR="$HOME/.config/backtest-or-nothing"

umask 077
mkdir -p "$DIR"
chmod 700 "$DIR"

read -rsp "DeepSeek API key (Enter keeps the current one): " key; echo
if [[ -n "$key" ]]; then
    printf 'DEEPSEEK_API_KEY=%s\n' "$key" > "$DIR/app.env"
elif [[ ! -f "$DIR/app.env" ]]; then
    echo "No key given and none stored yet." >&2
    exit 1
fi

read -rp "Site user name (Enter keeps the current one): " user
if [[ -n "$user" ]]; then
    if [[ ! "$user" =~ ^[A-Za-z0-9._-]+$ ]]; then
        echo "Use letters, digits, '.', '_' or '-' only." >&2
        exit 1
    fi
    read -rsp "Site password: " password; echo
    read -rsp "Repeat the password: " again; echo
    if [[ "$password" != "$again" ]]; then
        echo "The passwords differ." >&2
        exit 1
    fi
    if (( ${#password} < 12 )); then
        echo "Use at least 12 characters." >&2
        exit 1
    fi
    hash=$(printf '%s\n' "$password" | docker run --rm -i "$CADDY_IMAGE" caddy hash-password)
    # Single quotes: Docker Compose reads the value literally (a bcrypt hash contains '$').
    printf "BASIC_AUTH_USER=%s\nBASIC_AUTH_HASH='%s'\n" "$user" "$hash" > "$DIR/caddy.env"
elif [[ ! -f "$DIR/caddy.env" ]]; then
    echo "No user name given and none stored yet." >&2
    exit 1
fi

chmod 600 "$DIR"/*.env
echo "Saved in $DIR. Apply with: docker compose -f deploy/compose.yaml up -d"
