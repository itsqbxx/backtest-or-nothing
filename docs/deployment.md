# Deployment (private MVP on the home server)

The app runs on the owner's home server (Ubuntu, x86-64) in Docker Compose: the app
container and Caddy in front of it, which asks for a password. The site is published only on
the server's **Tailscale** address (`http://<tailscale-ip>:8090`): devices without Tailscale,
on the home network or the internet, cannot reach it. Plain HTTP is acceptable because
Tailscale encrypts the traffic; HTTPS comes with a domain (Stage 3D).

```
browser ──Tailscale──▶ <tailscale-ip>:8090 ─▶ caddy (password) ─▶ app:8000 ─▶ Binance, DeepSeek
                                                                    └─ volume app-data:
                                                                       runs.sqlite3, candle cache
```

## Where things are on the server

| What | Where |
|---|---|
| Code (git clone, read-only deploy key) | `~/backtest-or-nothing` |
| Addresses and port (not secret) | `~/backtest-or-nothing/deploy/.env` (from `deploy/.env.example`) |
| Secrets: DeepSeek key, site user and password hash | `~/.config/backtest-or-nothing/app.env`, `caddy.env` (mode 600, outside the repository) |
| Run history and candle cache | Docker volume `backtest-or-nothing_app-data` |
| Backups of the run history | `~/backups/backtest-or-nothing/runs-<UTC time>.sqlite3.gz` |
| Logs of the scheduled jobs | `~/backups/backtest-or-nothing/backup.log`, `boot.log` |

All commands below run on the server from `~/backtest-or-nothing`. From the laptop:
`ssh user@<tailscale-ip>` (the SSH key is in KeePassXC; unlock the database first).

## First installation

1. Docker with Compose; the user in the `docker` group; Tailscale up.
2. Read-only deploy key: `ssh-keygen -t ed25519 -N "" -f ~/.ssh/backtest_deploy`, add the
   public key in GitHub → repository Settings → Deploy keys (without write access), and in
   `~/.ssh/config`:
   ```
   Host github-backtest
     HostName github.com
     User git
     IdentityFile ~/.ssh/backtest_deploy
     IdentitiesOnly yes
   ```
3. `git clone github-backtest:itsqbxx/backtest-or-nothing.git ~/backtest-or-nothing`
4. `cp deploy/.env.example deploy/.env` and check the Tailscale address (`ip -4 -brief addr`).
5. `bash deploy/setup-secrets.sh` (asks for the DeepSeek key, the site user and password).
6. `docker compose -f deploy/compose.yaml up -d --build`
7. Scheduled jobs, `crontab -e`:
   ```
   17 3 * * * bash /home/<user>/backtest-or-nothing/deploy/backup.sh >> /home/<user>/backups/backtest-or-nothing/backup.log 2>&1
   @reboot bash /home/<user>/backtest-or-nothing/deploy/start-after-boot.sh >> /home/<user>/backups/backtest-or-nothing/boot.log 2>&1
   ```

## Everyday tasks

| Task | Command |
|---|---|
| Update to the newest commit | `bash deploy/update.sh` (pull, backup, rebuild, check) |
| Change the password or the DeepSeek key | `bash deploy/setup-secrets.sh`, then `docker compose -f deploy/compose.yaml up -d` |
| Back up now | `bash deploy/backup.sh` |
| Restore a backup | `bash deploy/restore.sh ~/backups/backtest-or-nothing/runs-<time>.sqlite3.gz` |
| Status | `docker compose -f deploy/compose.yaml ps` |
| App logs | `docker compose -f deploy/compose.yaml logs --tail 100 app` |

`update.sh` exits with an error unless the app is healthy and the site answers 401 without a
password. `restore.sh` backs up the current history first, so a restore can be undone with
the newest backup. Backups are never deleted automatically.

## When something is wrong

- **The site does not answer.** `docker compose -f deploy/compose.yaml ps`. If Caddy is not
  running after a reboot, Docker probably started before Tailscale had its address: see
  `boot.log`; `docker compose -f deploy/compose.yaml up -d` starts it.
- **"Binance is unavailable".** `curl -s -o /dev/null -w '%{http_code}\n'
  'https://api.binance.com/api/v3/klines?symbol=BTCUSDT&interval=1d&limit=1'` should print
  200.
- **Translation fails with HTTP 401.** The DeepSeek key is wrong or revoked: run
  `setup-secrets.sh` again.
- **SSH asks for a password or is refused.** The KeePassXC database on the laptop is locked,
  so the key is not in the SSH agent.

## Checks

Every push runs CI on GitHub (`.github/workflows/ci.yml`): ruff, the offline tests and a
Docker image that must become healthy. CI does not deploy; `update.sh` does.
