# مونتاج — استوديو الفيديو (@MontageEgBot)

Telegram bot that runs ffmpeg jobs on video/audio a user sends it, driven by a
persistent reply keyboard (no inline menus).

## Files
- `bot.py` — Telegram layer: long polling, reply keyboard, per-chat state machine, job queue.
- `montage.py` — the ffmpeg work: cut, join (files / video / audio), replace/mix audio,
  extract, convert, compress, speed, 9:16, title card, duplicate-audio removal,
  append audio at the end, burned subtitles, mute, loudness, frame grab, resize,
  rotate, image+audio → video.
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
- No transitions, no music library.
- Telegram Bot API lets a bot download at most 20 MB. Anything bigger has to come as a
  link (`🌐 تحميل من لينك`), which has no such limit up to `LINK_MAX` (600 MB).

## Features added Dec 2026
- **🔁 كشف التكرار** — `find_repeat()`: energy envelope in two bands (full + 1600–3600 Hz),
  50 ms fingerprint frames, offset voting, Pearson correlation at 10 ms, then a
  sample-level confirmation that also pins the exact edges. `cut_repeat()` removes the
  second copy from audio and video with a 0.2 s crossfade so A/V stay together.
  The bot reports what it found and waits for "اه" before cutting.
- **➕ صوت في الآخر** — `append_audio()`: matches the clip's mean level to the track
  (volumedetect), half a second of silence, limiter at 0.97, and `tpad` extends the last
  shot so the picture never stops before the audio.
- **💬 ترجمة على الفيديو** — `burn_subs()`: libass with the bundled Noto Sans Arabic,
  font size and bottom margin scaled to the real frame height, encoding sniffed
  (UTF-8/UTF-16/cp1256).

## Tests
```
python3 tests/test_montage_features.py   # الميزات على ملفات حقيقية بالأرقام
python3 tests/test_montage_bot.py        # البوت نفسه على سيرفر تيليجرام وهمي
```
