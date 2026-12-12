# مونتاج — استوديو الفيديو (@MontageEgBot)

Telegram bot that runs ffmpeg jobs on video/audio a user sends it, driven by a
persistent reply keyboard (no inline menus).

## Files
- `bot.py` — Telegram layer: long polling, reply keyboard, per-chat state machine, job queue.
- `montage.py` — the ffmpeg work: cut, join, replace/mix audio, extract, convert, compress, speed, 9:16, title card.
- `token.txt` — bot token (chmod 600). Never copy it into a message.
- `supervisor.sh` — restart loop; `watchdog.sh` — restarts everything if the poll heartbeat is older than 4 min.
- `logs/` — `bot.log`, `supervisor.log`, `watchdog.log`, `heartbeat`.
- `work/<chat_id>/` — downloaded inputs and outputs; outputs are deleted after sending.
- `state.json` — per-chat pending action and waiting files.
- `t/` — test media and `t/fake_tg_test.py`, an end-to-end suite against a local fake Bot API.

## Run
```
cd /downloads/montage-bot
setsid nohup bash supervisor.sh >/dev/null 2>&1 &
setsid nohup bash watchdog.sh  >/dev/null 2>&1 &
```
Needs python3 + requests + ffmpeg/ffprobe (`/opt/instinct/media/bin`) and a font
with Arabic shaping (`Noto Sans Arabic`, present). `MONTAGE_API` / `MONTAGE_FILE_API`
env vars point the bot at a fake API for tests.

## Known limits
- Telegram Bot API lets a bot download at most 20 MB (getFile) and upload 50 MB.
  Bigger incoming files are refused with an Arabic explanation.
- One worker thread: one job at a time (this host has 1 CPU).
- Title card is an overlay on the first 6 seconds, not a separate intro clip.
- No transitions, no burned-in subtitles, no music library.
