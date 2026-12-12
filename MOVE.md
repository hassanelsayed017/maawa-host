# Moving Maawa to another host

This repository holds the supervisor (Maawa) and the bots it runs. It was hosted on GitHub Actions for one day; that path is now **disabled on purpose** (see "Why Actions is off"). Everything needed to run it somewhere else is below.

## What runs

- **Maawa** (`run.py`, `maawa/`) — a Telegram supervisor: it starts bots, restarts them when they crash, caps memory, keeps logs, and answers `/host`, `/list`, `/logs`, `/start`, `/stop`, `/restart`, `/delete`.
- **Bots in `bots/<name>/`** — every folder there is seeded into Maawa at startup and shows in the `/host` counter. Today: `bots/montage/` (the video bot, @MontageEgBot).

## Layout

```
run.py                 entry point for Maawa
maawa/                 the supervisor (stdlib only, Python 3.8+)
bots/<name>/           one folder per bot; entry auto-detected (main.py, bot.py, index.js, run.sh, ...)
                       or set in bots/<name>/maawa.json {"runtime":"python","entry":"bot.py"}
job/run_job.sh         the GitHub Actions job script (lock, run, unlock) - not needed on a VPS
.github/workflows/     the Actions workflow (manual dispatch only, chaining removed)
deploy/maawa.service   systemd unit for a normal Linux host
install.sh             installs the runtimes on Ubuntu/Debian
data/                  runtime state: SQLite DB + one folder per bot (created at runtime, not in the repo)
```

## Secrets (names only - values never live in this repo)

| Secret | What it is |
| --- | --- |
| `MAAWA_TG_TOKEN` | @MaawaHostBot token from BotFather |
| `MAAWA_OWNER_ID` | 8093344403, the only Telegram user Maawa answers |
| `MONTAGE_TOKEN` | @MontageEgBot token; `bots/montage/bot.py` reads it from the environment, then falls back to `token.txt` |

On a VPS these become the lines of `.env` next to `run.py` (mode 600). `MONTAGE_TOKEN` must be exported into the process environment; the systemd unit's `EnvironmentFile` covers it.

## Starting it on a normal Linux host

```bash
sudo bash install.sh                      # python3, node, php, go, ruby, java, bash
sudo mkdir -p /opt/maawa && sudo cp -r . /opt/maawa && cd /opt/maawa
sudo useradd -r -s /bin/false maawa || true
sudo chown -R maawa:maawa /opt/maawa
cp .env.example .env && nano .env         # tokens + owner id (+ MONTAGE_TOKEN)
chmod 600 .env && chown maawa:maawa .env
sudo cp deploy/maawa.service /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now maawa
journalctl -u maawa -f
```

Maawa seeds `bots/` on every start, so a fresh host with the repo checked out and the three secrets set comes up with montage already running and counted.

## Why Actions is off

Two reasons, both the owner's call:
1. **Terms.** GitHub's Additional Product Terms limit hosted runners to the repository's own production, testing, deployment or publication, and warn against using Actions as a serverless runtime. Keeping bots alive 24/7 by chaining runs is neither.
2. **Data.** The runner's disk is ephemeral, so the only way to carry bot state between runs was the Actions cache. On a public repo that is not a safe place for user uploads, logs or anything that might hold a token. All cache save/restore was removed; the cache entries that exist hold an empty data tree (each ~900 bytes) and are not used any more.

## What is not in the repo

- No tokens, no `.env`, no `data/`.
- No bot state. On a VPS it lives in `data/` and survives reboots; on Actions it did not survive a run, which is the whole reason for moving.

## Limits that do not change with the host

- Telegram Bot API: a bot can download 20 MB per file and upload 50 MB. Montage's link button (`تحميل من لينك`) is the way past the download cap.
- One instance per token. Two copies polling the same token get 409 from Telegram and both stutter. The Actions workflow enforced this with an exclusive lock (`refs/heads/maawa-lock`); on a single VPS systemd does it for free.
- Montage runs ffmpeg inside its own process, so its memory limit is 1024 MB (set in the Actions job). On a VPS set `MAAWA_MEM_LIMIT_MB=1024` in `.env`.
