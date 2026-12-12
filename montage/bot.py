#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Montage bot: ffmpeg work over a Telegram reply keyboard."""
import json
import os
import queue
import re
import shutil
import sys
import threading
import time
import traceback

import requests

import montage as M

BASE = os.path.dirname(os.path.abspath(__file__))
TOKEN = (os.environ.get("MONTAGE_TOKEN") or open(os.path.join(BASE, "token.txt")).read()).strip()
API = os.environ.get("MONTAGE_API", "https://api.telegram.org/bot%s/") % TOKEN
FILE_API = os.environ.get("MONTAGE_FILE_API", "https://api.telegram.org/file/bot%s/") % TOKEN
WORK = os.path.join(BASE, "work")
LOGS = os.path.join(BASE, "logs")
STATE_FILE = os.path.join(BASE, "state.json")
HEARTBEAT = os.path.join(LOGS, "heartbeat")
MAX_IN = 20 * 1024 * 1024       # Bot API getFile limit
MAX_OUT = 49 * 1024 * 1024      # Bot API upload limit

os.makedirs(WORK, exist_ok=True)
os.makedirs(LOGS, exist_ok=True)

B = {
    "cut": "✂️ قص مقطع",
    "join": "🔗 دمج ملفات",
    "replace": "🎵 استبدال الصوت",
    "mix": "🎚️ خلط صوت",
    "extract": "🎧 استخراج الصوت",
    "convert": "🔄 تحويل صيغة",
    "compress": "📉 ضغط لحجم",
    "speed": "⏩ تغيير السرعة",
    "vertical": "📱 نسخة 9:16",
    "title": "🏷️ كارت عنوان",
    "help": "❓ مساعدة",
    "cancel": "❌ إلغاء",
}
LABEL_TO_KEY = {v: k for k, v in B.items()}

KEYBOARD = {
    "keyboard": [
        [{"text": B["cut"]}, {"text": B["join"]}],
        [{"text": B["replace"]}, {"text": B["mix"]}],
        [{"text": B["extract"]}, {"text": B["convert"]}],
        [{"text": B["compress"]}, {"text": B["speed"]}],
        [{"text": B["vertical"]}, {"text": B["title"]}],
        [{"text": B["help"]}, {"text": B["cancel"]}],
    ],
    "resize_keyboard": True,
    "is_persistent": True,
    "input_field_placeholder": "ابعت ملف، أو اختار من الأزرار تحت",
}

HELP = """أهلاً 👋
ابعت فيديو أو صوت، وبعدين اختار العملية من الكيبورد:

✂️ قص مقطع — تحدد من - إلى
🔗 دمج ملفات — ابعته الملفات ورا بعض، وبعدين اضغط دمج
🎵 استبدال الصوت — بتحط صوت جديد مكان القديم
🎚️ خلط صوت — الصوت الجديد يشتغل مع القديم
🎧 استخراج الصوت — تحويل الفيديو لـ mp3
🔄 تحويل صيغة — mp4 / mkv / webm / avi / mp3 / wav / m4a / ogg
📉 ضغط لحجم — تكتب الحجم بالميجا
⏩ تغيير السرعة — تكتب ×2 أو ×0.5
📱 نسخة 9:16 — ستوري/ريلز، خلفية ضبابية أو قص
🏷️ كارت عنوان — عنوان يظهر أول 6 ثواني

❌ إلغاء يمسح الملفات اللي مستنية.
الحد الأقصى للملف اللي بتبعته: 20 ميجا."""

S = {}
LOCK = threading.Lock()
JOBS = queue.Queue()


def log(*a):
    line = " ".join(str(x) for x in a)
    print(time.strftime("[%Y-%m-%d %H:%M:%S]"), line, flush=True)


def load_state():
    global S
    try:
        with open(STATE_FILE) as f:
            S = json.load(f)
    except Exception:
        S = {}


def save_state():
    tmp = STATE_FILE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(S, f, ensure_ascii=False)
    os.replace(tmp, STATE_FILE)


def chat_state(cid):
    cid = str(cid)
    with LOCK:
        st = S.setdefault(cid, {})
        st.setdefault("files", [])
        st.setdefault("pending", None)
        st.setdefault("params", {})
        return st


def clear_chat(cid):
    st = chat_state(cid)
    for f in st["files"]:
        try:
            os.remove(f["path"])
        except OSError:
            pass
    st["files"] = []
    st["pending"] = None
    st["params"] = {}
    save_state()


def call(method, timeout=70, **params):
    for attempt in range(3):
        try:
            r = requests.post(API + method, data=params, timeout=timeout)
            data = r.json()
            if not data.get("ok"):
                log("api error", method, str(data)[:300])
            return data
        except Exception as e:
            log("api exception", method, repr(e))
            time.sleep(2 * (attempt + 1))
    return {"ok": False}


def send(chat_id, text, keyboard=True, reply_to=None):
    p = {"chat_id": chat_id, "text": text, "disable_web_page_preview": True}
    if reply_to:
        p["reply_to_message_id"] = reply_to
    if keyboard:
        p["reply_markup"] = json.dumps(KEYBOARD)
    return call("sendMessage", **p)


def send_file(chat_id, path, caption=""):
    size = os.path.getsize(path)
    if size > MAX_OUT:
        send(chat_id, "النتيجة حجمها %s ومينفعش تتبعت على تليجرام (الحد 50 ميجا). "
                      "قلل الحجم أو ضغطها الأول." % M.human_size(size))
        return False
    ext = os.path.splitext(path)[1].lower()
    name = os.path.basename(path)
    with open(path, "rb") as fh:
        if ext in (".mp4", ".mov"):
            data = {"chat_id": chat_id, "caption": caption, "supports_streaming": "true"}
            r = requests.post(API + "sendVideo", data=data,
                              files={"video": (name, fh)}, timeout=600).json()
        elif ext in (".mp3", ".m4a"):
            data = {"chat_id": chat_id, "caption": caption, "title": name}
            r = requests.post(API + "sendAudio", data=data,
                              files={"audio": (name, fh)}, timeout=600).json()
        else:
            data = {"chat_id": chat_id, "caption": caption}
            r = requests.post(API + "sendDocument", data=data,
                              files={"document": (name, fh)}, timeout=600).json()
    if not r.get("ok"):
        log("send_file failed", str(r)[:300])
        send(chat_id, "الملف اتعمل بس مبعرفتش أبعته: %s"
             % str(r.get("description", ""))[:200])
        return False
    return True


def download(file_id, cid, suffix):
    d = call("getFile", file_id=file_id)
    if not d.get("ok"):
        return None, "مش قادر أوصل للملف من تليجرام"
    fp = d["result"]["file_path"]
    size = d["result"].get("file_size") or 0
    if size > MAX_IN:
        return None, "الملف أكبر من 20 ميجا، وتليجرام بيمنع البوت ينزّله."
    url = FILE_API + fp
    ext = os.path.splitext(fp)[1] or suffix or ".bin"
    d_dir = os.path.join(WORK, str(cid))
    os.makedirs(d_dir, exist_ok=True)
    dest = os.path.join(d_dir, "in_%d_%d%s" % (int(time.time()), len(os.listdir(d_dir)), ext))
    with requests.get(url, stream=True, timeout=300) as r:
        r.raise_for_status()
        with open(dest, "wb") as f:
            for chunk in r.iter_content(1 << 16):
                f.write(chunk)
    return dest, None


def describe(path):
    try:
        i = M.info(path)
        bits = []
        if i["has_video"]:
            bits.append("فيديو %dx%d" % (i["width"], i["height"]))
        if i["has_audio"]:
            bits.append("فيه صوت")
        else:
            bits.append("من غير صوت")
        bits.append("المدة " + M.fmt_time(i["duration"]))
        bits.append(M.human_size(os.path.getsize(path)))
        return " • ".join(bits)
    except Exception as e:
        return "ملف (%s)" % str(e)[:80]


def parse_range(text):
    nums = re.findall(r"\d+(?:[.,]\d+)?(?::\d+(?:[.,]\d+)?){0,2}", text)
    if len(nums) < 2:
        raise M.MontageError("محتاج وقتين، مثال: 0:10 - 0:45")
    return M.parse_time(nums[0]), M.parse_time(nums[1])


def parse_number(text):
    t = text.strip().replace(",", ".").replace("٫", ".")
    m = re.search(r"\d+(?:\.\d+)?", t)
    if not m:
        raise M.MontageError("محتاج رقم، مثال: 5")
    return float(m.group(0))


def run_job(cid, action, params):
    st = chat_state(cid)
    files = [f["path"] for f in st["files"]]
    outdir = os.path.join(WORK, str(cid))
    os.makedirs(outdir, exist_ok=True)
    stamp = int(time.time())
    out = None
    try:
        if action == "cut":
            out = M.cut(files[0], params["start"], params["end"],
                        os.path.join(outdir, "cut_%d.mp4" % stamp))
            caption = "✂️ مقصوص من %s إلى %s" % (M.fmt_time(params["start"]),
                                                 M.fmt_time(params["end"]))
        elif action == "join":
            out = M.join(files, os.path.join(outdir, "join_%d.mp4" % stamp))
            caption = "🔗 مدموج: %d ملفات" % len(files)
        elif action in ("replace", "mix"):
            video = next((f for f in files if M.info(f)["has_video"]), None)
            audio = params.get("audio")
            if not video or not audio:
                raise M.MontageError("محتاج فيديو وملف صوت")
            out = M.replace_audio(video, audio,
                                  os.path.join(outdir, "audio_%d.mp4" % stamp),
                                  mix=(action == "mix"))
            caption = "🎚️ الصوت اتخلط مع الأصلي" if action == "mix" else "🎵 الصوت اتستبدل"
        elif action == "extract":
            out = M.extract_audio(files[0], os.path.join(outdir, "audio_%d.mp3" % stamp))
            caption = "🎧 الصوت مستخرج"
        elif action == "convert":
            tgt = params["target"]
            out = M.convert(files[0], tgt, os.path.join(outdir, "conv_%d.%s" % (stamp, tgt)))
            caption = "🔄 اتحول إلى %s" % tgt
        elif action == "compress":
            out = M.compress(files[0], params["mb"], os.path.join(outdir, "small_%d.mp4" % stamp))
            caption = "📉 مضغوط لحجم %s ميجا" % params["mb"]
        elif action == "speed":
            out = M.speed(files[0], params["factor"], os.path.join(outdir, "speed_%d.mp4" % stamp))
            caption = "⏩ السرعة ×%s" % params["factor"]
        elif action == "vertical":
            out = M.vertical(files[0], os.path.join(outdir, "vert_%d.mp4" % stamp),
                             mode=params.get("mode", "blur"))
            caption = "📱 نسخة 9:16"
        elif action == "title":
            out = M.title(files[0], params["title"], os.path.join(outdir, "title_%d.mp4" % stamp),
                          subtitle=params.get("subtitle", ""))
            caption = "🏷️ كارت العنوان اتحط"
        else:
            raise M.MontageError("عملية غير معروفة")
        info = M.info(out)
        caption += "\n%s • %s" % (M.human_size(os.path.getsize(out)),
                                  M.fmt_time(info["duration"]))
        send_file(cid, out, caption)
        log("job done", cid, action, os.path.basename(out))
    except M.MontageError as e:
        send(cid, "مقدرتش أكمّل: %s" % str(e)[:400])
        log("job fail", cid, action, str(e)[:200])
    except Exception as e:
        send(cid, "حصل خطأ غير متوقع، جرّب تاني أو بملف تاني.")
        log("job crash", cid, action, repr(e), traceback.format_exc()[-600:])
    finally:
        if out and os.path.exists(out):
            try:
                os.remove(out)
            except OSError:
                pass


def worker():
    while True:
        cid, action, params = JOBS.get()
        try:
            run_job(cid, action, params)
        except Exception:
            log("worker crash", traceback.format_exc()[-400:])
        JOBS.task_done()


def ask(cid, action, st):
    """Prompt for the parameters an action needs, or start it now."""
    if action == "cut":
        st["pending"] = "cut"
        send(cid, "من - إلى؟ مثال: 0:10 - 0:45 أو 10-45 (بالثواني)")
    elif action == "join":
        if len(st["files"]) < 2:
            st["pending"] = "join"
            send(cid, "ابعت الملفات اللي عايز تدمجها، ملف ورا التاني، وبعدين اكتب: تمام")
        else:
            start(cid, "join", st, {})
    elif action in ("replace", "mix"):
        videos = [f for f in st["files"] if f["kind"] == "video"]
        audios = [f for f in st["files"] if f["kind"] == "audio"]
        if not videos:
            send(cid, "محتاج فيديو الأول. ابعته وبعدين اختار العملية تاني.")
            return
        if audios:
            start(cid, action, st, {"audio": audios[-1]["path"]})
        else:
            st["pending"] = "audio_" + action
            send(cid, "ابعت الملف الصوتي (mp3 / m4a / voice) دلوقتي.")
    elif action == "extract":
        start(cid, "extract", st, {})
    elif action == "convert":
        st["pending"] = "convert"
        send(cid, "اكتب الصيغة: mp4 / mkv / webm / avi / mp3 / wav / m4a / ogg")
    elif action == "compress":
        st["pending"] = "compress"
        send(cid, "الحجم المطلوب بالميجا؟ مثال: 5")
    elif action == "speed":
        st["pending"] = "speed"
        send(cid, "السرعة؟ مثال: 2 (أسرع مرتين) أو 0.5 (نص السرعة)")
    elif action == "vertical":
        st["pending"] = "vertical"
        send(cid, "1 = قص من النص، 2 = خلفية ضبابية (الافتراضي 2)")
    elif action == "title":
        st["pending"] = "title"
        send(cid, "اكتب العنوان. لو عايز سطر تحتيه اكتب: العنوان | السطر التاني")


def start(cid, action, st, params):
    st["pending"] = None
    save_state()
    send(cid, "⏳ شغال على %s…" % B[action])
    JOBS.put((cid, action, params))


def on_params(cid, text, st):
    pend = st["pending"]
    try:
        if pend == "cut":
            a, b = parse_range(text)
            if b <= a:
                raise M.MontageError("النهاية لازم تكون بعد البداية")
            start(cid, "cut", st, {"start": a, "end": b})
        elif pend == "join":
            if len(st["files"]) < 2:
                send(cid, "لسه محتاج ملفين على الأقل. ابعتهّم.")
                return
            start(cid, "join", st, {})
        elif pend == "convert":
            tgt = text.strip().lower().lstrip(".").split()[0] if text.strip() else ""
            if tgt not in M.TARGETS:
                send(cid, "صيغة مش مدعومة. اختار من: mp4 / mkv / webm / avi / mp3 / wav / m4a / ogg")
                return
            start(cid, "convert", st, {"target": tgt})
        elif pend == "compress":
            mb = parse_number(text)
            if not (0.3 <= mb <= 45):
                send(cid, "الحجم لازم يكون بين 0.3 و 45 ميجا.")
                return
            start(cid, "compress", st, {"mb": mb})
        elif pend == "speed":
            f = parse_number(text)
            if not (0.1 <= f <= 10):
                send(cid, "السرعة بين 0.1 و 10.")
                return
            start(cid, "speed", st, {"factor": f})
        elif pend == "vertical":
            mode = "crop" if text.strip().startswith("1") else "blur"
            start(cid, "vertical", st, {"mode": mode})
        elif pend == "title":
            parts = [p.strip() for p in text.split("|")]
            if not parts[0]:
                send(cid, "اكتب عنوان أول.")
                return
            start(cid, "title", st, {"title": parts[0],
                                     "subtitle": parts[1] if len(parts) > 1 else ""})
        else:
            send(cid, "اختار عملية من الأزرار.")
    except M.MontageError as e:
        send(cid, str(e))


def on_file(cid, msg, st):
    if msg.get("video"):
        f, kind, suffix = msg["video"], "video", ".mp4"
    elif msg.get("video_note"):
        f, kind, suffix = msg["video_note"], "video", ".mp4"
    elif msg.get("audio"):
        f, kind, suffix = msg["audio"], "audio", os.path.splitext(msg["audio"].get("file_name") or "")[1] or ".mp3"
    elif msg.get("voice"):
        f, kind, suffix = msg["voice"], "audio", ".ogg"
    elif msg.get("document"):
        f = msg["document"]
        name = (f.get("file_name") or "").lower()
        kind = "video" if os.path.splitext(name)[1] in (".mp4", ".mov", ".mkv", ".webm", ".avi") else "audio"
        suffix = os.path.splitext(name)[1] or ".bin"
    else:
        return False
    size = f.get("file_size") or 0
    if size > MAX_IN:
        send(cid, "الملف أكبر من 20 ميجا وتليجرام بيمنع البوت ينزّله. "
                  "قسّمه أو ضغطه الأول على جهازك.")
        return True
    send(cid, "⏳ بنزّل الملف…")
    path, err = download(f["file_id"], cid, suffix)
    if err:
        send(cid, err)
        return True
    st["files"].append({"path": path, "kind": kind, "info": describe(path)})
    save_state()
    n = len(st["files"])
    head = "استلمت: %s" % describe(path)
    if n == 1:
        send(cid, head + "\nاختار العملية من الكيبورد 👇")
    else:
        send(cid, head + "\n(عندك %d ملفات مستنية — دمج بياخدهم كلهم بالترتيب)" % n)
    pend = st["pending"]
    if pend and pend.startswith("audio_"):
        action = pend.split("_", 1)[1]
        if kind == "audio":
            start(cid, action, st, {"audio": path})
        else:
            send(cid, "ده فيديو مش صوت. ابعته صوت.")
    return True


def handle(msg):
    cid = msg["chat"]["id"]
    st = chat_state(cid)
    text = (msg.get("text") or "").strip()
    if on_file(cid, msg, st):
        return
    if not text:
        send(cid, "ابعت فيديو أو صوت، أو اختار من الأزرار.")
        return
    low = text.lower()
    if low in ("/start", "/help", B["help"]):
        send(cid, HELP)
        return
    if low in ("/cancel", B["cancel"]):
        clear_chat(cid)
        send(cid, "تم الإلغاء، الملفات اتمسحت. ابعت ملف جديد وقتما تحب.")
        return
    key = LABEL_TO_KEY.get(text)
    if key is None:
        if st["pending"]:
            on_params(cid, text, st)
        else:
            send(cid, "مش فاهم. ابعت ملف أو اختار من الأزرار 👇")
        return
    if key in ("help",):
        send(cid, HELP)
        return
    if key == "cancel":
        clear_chat(cid)
        send(cid, "تم الإلغاء.")
        return
    if not st["files"]:
        send(cid, "ابعت الملف الأول، وبعدين اختار العملية 👇")
        return
    ask(cid, key, st)


def main():
    load_state()
    threading.Thread(target=worker, daemon=True).start()
    me = call("getMe")
    log("bot up:", json.dumps(me.get("result", {}), ensure_ascii=False))
    offset = None
    fails = 0
    while True:
        try:
            params = {"timeout": 50, "allowed_updates": json.dumps(["message"])}
            if offset:
                params["offset"] = offset
            r = requests.get(API + "getUpdates", params=params, timeout=70).json()
            with open(HEARTBEAT, "w") as f:
                f.write(str(int(time.time())))
            fails = 0
            for upd in r.get("result", []):
                offset = upd["update_id"] + 1
                msg = upd.get("message")
                if not msg:
                    continue
                try:
                    handle(msg)
                except Exception:
                    log("handle crash", traceback.format_exc()[-800:])
        except Exception as e:
            fails += 1
            log("poll error", repr(e), "fails=", fails)
            time.sleep(min(30, 3 * fails))


if __name__ == "__main__":
    main()
