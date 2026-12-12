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


## Environment variables the host must supply

Required:

| Variable | What it is | Example |
| --- | --- | --- |
| `MAAWA_TG_TOKEN` | @MaawaHostBot token from BotFather | `123456789:AA...` |
| `MAAWA_OWNER_ID` | the one Telegram user Maawa answers, everything else is refused | `8093344403` |
| `MONTAGE_TOKEN` | @MontageEgBot token, read by `bots/montage/bot.py` from the environment | `987654321:AA...` |

Optional, with the defaults Maawa uses if they are absent:

| Variable | Default | What it does |
| --- | --- | --- |
| `MAAWA_DATA` | `/data` in the container, `./data` outside it | where the SQLite DB and every bot's folder live. Point it at the mounted volume |
| `MAAWA_MAX_RUNNING` | `4` | how many bots may run at once |
| `MAAWA_MAX_BOTS` | `20` | how many bots may be stored |
| `MAAWA_MEM_LIMIT_MB` | `384` | memory cap per bot. **Set `1024` for montage**, it runs ffmpeg inside its own process |
| `MAAWA_FILE_LIMIT_MB` | `64` | largest file a bot may write. `256` for montage |
| `MAAWA_MAX_UPLOAD_MB` | `15` | largest file accepted from Telegram |
| `MAAWA_LOG_MAX_BYTES` | `5242880` | log rotation size per bot |
| `MAAWA_BACKOFF` | `10,30,60,120,300` | restart delays after a crash, then it stops |
| `MAAWA_STABLE_SECONDS` | `300` | uptime that resets the crash counter |
| `MAAWA_INSTALL_DEPS` | `1` | install a bot's requirements.txt / package.json on start |
| `MAAWA_EXTRA_CHATS` | empty | extra chat ids allowed to command the bot |

Per bot, what it needs beyond that:

- `bots/montage/` — `MONTAGE_TOKEN`, and `ffmpeg` on PATH (its `imageio-ffmpeg` package also ships one as a fallback). Python deps `requests` and `imageio-ffmpeg`, both in the root `requirements.txt`. Its own state is `state.json`, `logs/` and `work/` inside its folder under `MAAWA_DATA`.

## Container

```bash
docker build -t maawa .
docker run -d --name maawa --restart unless-stopped \
  -e MAAWA_TG_TOKEN=... -e MAAWA_OWNER_ID=8093344403 -e MONTAGE_TOKEN=... \
  -e MAAWA_MEM_LIMIT_MB=1024 -e MAAWA_FILE_LIMIT_MB=256 \
  -v maawa-data:/data maawa
docker logs -f maawa
```

Railway rejects a Dockerfile `VOLUME` line, so the image does not declare one; attach the platform volume at `/data` instead (Railway) or pass `-v maawa-data:/data` (plain Docker). `run.py` is the foreground process, so the container lives and dies with Maawa. State is on `/data` (`MAAWA_DATA`), which is a volume; without a volume every restart starts empty. No cache, no Actions, nothing GitHub-specific in this path. The image installs ffmpeg and nodejs; PHP, Ruby, Go and Java are a commented `apt-get` line in the Dockerfile if a bot needs them.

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
