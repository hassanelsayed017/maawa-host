#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Montage bot: ffmpeg work over a Telegram reply keyboard.

كل عملية بتشتغل على صوت أو فيديو: لو الملف صوت والعملية محتاجة صورة بنقول له،
ولو العملية صوتية والملف فيديو بنطلع الصوت منه.
"""
import json
import os
import queue
import re
import threading
import time
import traceback
from urllib.parse import urlparse

import requests

import montage as M

BASE = os.path.dirname(os.path.abspath(__file__))
TOKEN = (os.environ.get("MONTAGE_TOKEN") or open(os.path.join(BASE, "token.txt")).read()).strip()
API = os.environ.get("MONTAGE_API") or "https://api.telegram.org/bot%s/" % TOKEN
FILE_API = os.environ.get("MONTAGE_FILE_API") or "https://api.telegram.org/file/bot%s/" % TOKEN
if "%s" in API:
    API = API % TOKEN
if "%s" in FILE_API:
    FILE_API = FILE_API % TOKEN
WORK = os.environ.get("MONTAGE_WORK") or os.path.join(BASE, "work")
LOGS = os.path.join(BASE, "logs")
STATE_FILE = os.path.join(BASE, "state.json")
HEARTBEAT = os.path.join(LOGS, "heartbeat")
MAX_IN = 20 * 1024 * 1024       # حد تيليجرام للتنزيل (getFile)
MAX_OUT = 49 * 1024 * 1024      # حد الرفع على تيليجرام
LINK_MAX = 1024 * 1024 * 1024   # حد أنا حاطه للسيرفر (مش حد تيليجرام)

VID_EXT = (".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v", ".flv", ".ts", ".3gp", ".mpg", ".mpeg")
AUD_EXT = (".mp3", ".m4a", ".wav", ".aac", ".ogg", ".opus", ".flac", ".amr", ".wma", ".aiff")
IMG_EXT = (".jpg", ".jpeg", ".png", ".webp", ".bmp")
SUB_EXT = (".srt", ".vtt", ".ass", ".ssa")

os.makedirs(WORK, exist_ok=True)
os.makedirs(LOGS, exist_ok=True)

B = {
    "cut": "✂️ قص مقطع",
    "join": "🔗 دمج ملفات",
    "join_video": "🎬 دمج فيديو",
    "join_audio": "🔊 دمج صوت",
    "replace": "🎵 استبدال الصوت",
    "mix": "🎚️ خلط صوت",
    "extract": "🎧 استخراج الصوت",
    "convert": "🔄 تحويل صيغة",
    "compress": "📉 ضغط لحجم",
    "speed": "⏩ تغيير السرعة",
    "vertical": "📱 نسخة 9:16",
    "title": "🏷️ كارت عنوان",
    "dup": "🔁 كشف التكرار",
    "append": "➕ صوت في الآخر",
    "subs": "💬 ترجمة على الفيديو",
    "mute": "🔇 كتم الصوت",
    "loud": "🔊 ضبط مستوى الصوت",
    "frame": "🖼️ صورة من الفيديو",
    "resize": "📐 جودة الفيديو",
    "rotate": "🔃 تدوير الفيديو",
    "image_audio": "🎞️ صورة + صوت = فيديو",
    "info": "📋 معلومات الملف",
    "link": "🌐 تحميل من لينك",
    "help": "❓ مساعدة",
    "cancel": "❌ إلغاء",
}
LABEL_TO_KEY = {v: k for k, v in B.items()}

KEYBOARD = {
    "keyboard": [
        [{"text": B["cut"]}, {"text": B["join"]}],
        [{"text": B["join_video"]}, {"text": B["join_audio"]}],
        [{"text": B["replace"]}, {"text": B["mix"]}],
        [{"text": B["extract"]}, {"text": B["convert"]}],
        [{"text": B["compress"]}, {"text": B["speed"]}],
        [{"text": B["vertical"]}, {"text": B["title"]}],
        [{"text": B["dup"]}, {"text": B["append"]}],
        [{"text": B["subs"]}, {"text": B["mute"]}],
        [{"text": B["loud"]}, {"text": B["frame"]}],
        [{"text": B["resize"]}, {"text": B["rotate"]}],
        [{"text": B["image_audio"]}, {"text": B["info"]}],
        [{"text": B["link"]}, {"text": B["help"]}],
        [{"text": B["cancel"]}],
    ],
    "resize_keyboard": True,
    "is_persistent": True,
    "input_field_placeholder": "ابعت ملف أو لينك، أو اختار من الأزرار تحت",
}

HELP = """أهلاً 👋
ابعت فيديو أو صوت (أو لينك)، وبعدين اختار العملية:

✂️ قص مقطع — تحدد من - إلى
🔗 دمج ملفات — الملفات ورا بعض، وبعدين اكتب: تمام
🎬 دمج فيديو — تدمج فيديوهات على مقاس واحد
🔊 دمج صوت — تطلع الصوت من أي ملفات وتلزقه ورا بعضه
🎵 استبدال الصوت — بتحط صوت جديد مكان القديم
🎚️ خلط صوت — الصوت الجديد يشتغل مع القديم
🎧 استخراج الصوت — تحويل الفيديو لـ mp3
🔄 تحويل صيغة — mp4 / mkv / webm / avi / mp3 / wav / m4a / ogg
📉 ضغط لحجم — تكتب الحجم بالميجا
⏩ تغيير السرعة — تكتب ×2 أو ×0.5
📱 نسخة 9:16 — ستوري/ريلز، خلفية ضبابية أو قص
🏷️ كارت عنوان — عنوان يظهر أول 6 ثواني
🔁 كشف التكرار — يلاقي مقطع الصوت اللي اتكرر ويشيل التاني
➕ صوت في الآخر — يلزق مقطع صوت في آخر الفيديو بنفس المستوى
💬 ترجمة على الفيديو — تحرق ملف srt على الصورة
🔇 كتم الصوت — فيديو من غير صوت
🔊 ضبط مستوى الصوت — يظبط الصوت على مستوى يوتيوب
🖼️ صورة من الفيديو — صورة عند ثانية معينة
📐 جودة الفيديو — 480 / 720 / 1080
🔃 تدوير الفيديو — 90 / 180 / 270
🎞️ صورة + صوت = فيديو — صورة ثابتة مع صوت
📋 معلومات الملف — كل تفاصيل الملف
🌐 تحميل من لينك — ابعت أي لينك وأنا هنزّله

❌ إلغاء يمسح الملفات اللي مستنية.

حد تيليجرام للبوت 20 ميجا في التنزيل (ده حد تيليجرام نفسه).
لو ملفك أكبر: ارفعه على درايف أو أي لينك وابعتهولي هنا، وأنا هنزّله بنفسي."""

S = {}
LOCK = threading.Lock()
JOBS = queue.Queue()
last_conflict = [0.0]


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
        elif ext in (".jpg", ".jpeg", ".png"):
            data = {"chat_id": chat_id, "caption": caption}
            r = requests.post(API + "sendPhoto", data=data,
                              files={"photo": (name, fh)}, timeout=600).json()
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


def too_big_message():
    return ("الملف أكبر من 20 ميجا، وتيليجرام بيمنع البوت ينزّله "
            "(ده حد تيليجرام نفسه مش إعداد مني).\n"
            "الحل: ارفعه على درايف أو أي لينك وابعتهولي هنا كلهينك، وأنا هنزّله بنفسي "
            "وأشتغل عليه عادي.")


def download(file_id, cid, suffix):
    d = call("getFile", file_id=file_id)
    if not d.get("ok"):
        return None, "مش قادر أوصل للملف من تليجرام"
    fp = d["result"]["file_path"]
    size = d["result"].get("file_size") or 0
    if size > MAX_IN:
        return None, too_big_message()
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
    got = os.path.getsize(dest)
    if got <= 0:
        os.remove(dest)
        return None, "الملف نزل فاضي، جرّب تبعته تاني."
    if size and got < size:
        os.remove(dest)
        return None, ("الملف نزل ناقص (%s من %s) — يمكن النت قطع. ابعته تاني."
                      % (M.human_size(got), M.human_size(size)))
    return dest, None


def download_url(url, cid):
    """بينزّل أي لينك مباشر (درايف/أرشيف/أي حاجة) من غير حد الـ20 ميجا."""
    d_dir = os.path.join(WORK, str(cid))
    os.makedirs(d_dir, exist_ok=True)
    name = os.path.basename(urlparse(url).path) or "link"
    ext = os.path.splitext(name)[1].lower()
    dest = os.path.join(d_dir, "url_%d%s" % (int(time.time()), ext if len(ext) <= 6 else ".bin"))
    with requests.get(url, stream=True, timeout=60, allow_redirects=True,
                      headers={"User-Agent": "Mozilla/5.0"}) as r:
        r.raise_for_status()
        ctype = (r.headers.get("Content-Type") or "").lower()
        if ctype.startswith(("text/html", "application/xhtml")):
            raise M.MontageError(
                "اللينك ده صفحة ويب مش ملف. افتح الصفحة، نزّل الملف منها، "
                "وابعتلي اللينك المباشر للملف نفسه.")
        size = int(r.headers.get("Content-Length") or 0)
        if size > LINK_MAX:
            raise M.MontageError(
                "الملف اللي في اللينك أكبر من %s. الحد ده أنا حاطه للسيرفر اللي "
                "بيشتغل عليه البوت، مش حد تيليجرام. قسّمه أو ضغطه الأول."
                % M.human_size(LINK_MAX))
        got = 0
        with open(dest, "wb") as f:
            for chunk in r.iter_content(1 << 16):
                got += len(chunk)
                if got > LINK_MAX:
                    raise M.MontageError("الملف أكبر من %s" % M.human_size(LINK_MAX))
                f.write(chunk)
    if got < 1024:
        raise M.MontageError("اللينك رجّع حاجة فاضية — يمكن محتاج تسجيل دخول")
    try:
        probe = M.info(dest)
    except Exception:
        probe = None
    if not probe or not (probe["has_video"] or probe["has_audio"]):
        try:
            os.remove(dest)
        except OSError:
            pass
        raise M.MontageError("نزّلت اللينك بس مش قادر أقراه كملف صوت أو فيديو. "
                             "اتأكد إنه لينك مباشر للملف نفسه.")
    return dest


def kind_of(path, declared=None):
    ext = os.path.splitext(path)[1].lower()
    if ext in SUB_EXT:
        return "subtitle"
    if ext in IMG_EXT:
        return "image"
    if ext in VID_EXT:
        return "video"
    if ext in AUD_EXT:
        return "audio"
    if declared:
        return declared
    try:
        i = M.info(path)
        return "video" if i["has_video"] and i["duration"] > 0 else "audio"
    except Exception:
        return "file"


def describe(path, kind=None):
    kind = kind or kind_of(path)
    try:
        if kind == "subtitle":
            return "ملف ترجمة (%d سطر)" % M.subtitle_cues(path)
        if kind == "image":
            i = M.info(path)
            return "صورة %dx%d" % (i["width"], i["height"])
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


def ensure_files(cid, st):
    """السيرفر بيعيد التشغيل ومجلد الملفات المؤقت بيتمسح: نرجّع اللي نقدر نرجّعه.

    بيرجّع عدد الملفات اللي ضاعت ومقدرناش نرجّعها.
    """
    kept, lost = [], 0
    for f in st["files"]:
        try:
            if os.path.exists(f["path"]) and os.path.getsize(f["path"]) > 0:
                kept.append(f)
                continue
        except OSError:
            pass
        fid = f.get("file_id")
        if fid:                                   # ننزّله من تيليجرام تاني
            path, err = download(fid, cid, os.path.splitext(f["path"])[1] or ".bin")
            if path:
                f["path"] = path
                f["info"] = describe(path, f.get("kind"))
                kept.append(f)
                log("re-downloaded", cid, os.path.basename(path))
                continue
            log("re-download failed", cid, str(err)[:120])
        lost += 1
    if lost or len(kept) != len(st["files"]):
        st["files"] = kept
        save_state()
    return lost


def pick_video(files):
    return next((f for f in files if f["kind"] == "video"), None)


def main_file(st):
    """الملف اللي العملية هتشتغل عليه: أول فيديو، وإلا أول ملف."""
    v = pick_video(st["files"])
    if v:
        return v["path"]
    return st["files"][0]["path"] if st["files"] else None


def out_ext(path):
    try:
        return ".mp4" if M.info(path)["has_video"] else ".mp3"
    except Exception:
        return ".mp4"


def info_text(path):
    i = M.info(path)
    lines = ["📋 " + os.path.basename(path)]
    if i["has_video"]:
        lines.append("صورة: %dx%d — %s — %.0f فريم/ثانية"
                     % (i["width"], i["height"], i["vcodec"], i["fps"]))
    if i["has_audio"]:
        lines.append("صوت: %s — %d قناة" % (i["acodec"], i["channels"]))
    lines.append("المدة: " + M.fmt_time(i["duration"]))
    lines.append("الحجم: " + M.human_size(os.path.getsize(path)))
    return "\n".join(lines)


def run_job(cid, action, params):
    st = chat_state(cid)
    if action != "link":
        lost = ensure_files(cid, st)
        if lost:
            send(cid, "ملف كان مستني على السيرفر وضاع (السيرفر بيعيد التشغيل وبيمسح "
                      "الملفات المؤقتة). ابعته تاني وأنا هكمّل.")
            if not st["files"]:
                return
    files = [f["path"] for f in st["files"]]
    outdir = os.path.join(WORK, str(cid))
    os.makedirs(outdir, exist_ok=True)
    stamp = int(time.time())
    out = None
    try:
        if action == "link":
            path = download_url(params["url"], cid)
            kind = kind_of(path)
            st["files"].append({"path": path, "kind": kind, "info": describe(path, kind)})
            save_state()
            send(cid, "نزّلت الملف: %s\nاختار العملية من الكيبورد 👇" % describe(path, kind))
            return
        if action == "info":
            if not files:
                raise M.MontageError("مفيش ملفات، ابعت ملف الأول")
            send(cid, "\n".join(info_text(f) for f in files[:5]))
            return
        if action == "dup_find":
            src = main_file(st)
            if not src:
                raise M.MontageError("مفيش ملفات، ابعت ملف الأول")
            found = M.find_repeat(src)
            if not found:
                send(cid, "🔁 دوّرت في الصوت وملقيتش تكرار واضح. الملف زي ما هو.")
                return
            st = chat_state(cid)
            st["pending"] = "dup_yes"
            st["params"]["dup"] = {"src": src, "start2": found["start2"],
                                   "length": found["length"]}
            save_state()
            send(cid, "🔁 لقيت مقطع متكرر:\n"
                      "الأصلي: من %s لـ %s\n"
                      "المكرر: من %s لـ %s\n"
                      "هشيل %s من التاني (الفرق بينهم %s).\n"
                      "أقصه؟ اكتب: اه أو لا"
                 % (M.fmt_time(found["start1"]),
                    M.fmt_time(found["start1"] + found["length"]),
                    M.fmt_time(found["start2"]),
                    M.fmt_time(found["start2"] + found["length"]),
                    M.fmt_time(found["length"]),
                    M.fmt_time(found["lag"])))
            return
        if not files:
            raise M.MontageError("مفيش ملفات، ابعت ملف الأول")

        if action == "cut":
            src = main_file(st)
            out = M.cut(src, params["start"], params["end"],
                        os.path.join(outdir, "cut_%d%s" % (stamp, out_ext(src))))
            caption = "✂️ مقصوص من %s إلى %s" % (M.fmt_time(params["start"]),
                                                 M.fmt_time(params["end"]))
        elif action == "join":
            ext = ".mp4" if any(f["kind"] == "video" for f in st["files"]) else ".mp3"
            out = M.join(files, os.path.join(outdir, "join_%d%s" % (stamp, ext)))
            caption = "🔗 مدموج: %d ملفات" % len(files)
        elif action == "join_audio":
            out = M.join_audio(files, os.path.join(outdir, "jaudio_%d.mp3" % stamp))
            caption = "🔊 الصوت مدموج من %d ملفات" % len(files)
        elif action == "join_video":
            vids = [f["path"] for f in st["files"] if f["kind"] == "video"]
            if not vids:
                raise M.MontageError("دمج الفيديو محتاج ملف فيديو على الأقل. "
                                     "لو عندك صوت بس، استخدم دمج صوت.")
            out = M.join(vids, os.path.join(outdir, "jvideo_%d.mp4" % stamp))
            caption = "🎬 مدموج: %d فيديو" % len(vids)
        elif action in ("replace", "mix"):
            main = main_file(st)
            audio = params.get("audio")
            if not main or not audio:
                raise M.MontageError("محتاج ملف وملف صوت")
            out = M.replace_audio(main, audio,
                                  os.path.join(outdir, "audio_%d%s" % (stamp, out_ext(main))),
                                  mix=(action == "mix"))
            caption = "🎚️ الصوت اتخلط مع الأصلي" if action == "mix" else "🎵 الصوت اتستبدل"
        elif action == "extract":
            out = M.extract_audio(main_file(st), os.path.join(outdir, "audio_%d.mp3" % stamp))
            caption = "🎧 الصوت مستخرج"
        elif action == "convert":
            tgt = params["target"]
            src = main_file(st)
            out = M.convert(src, tgt, os.path.join(outdir, "conv_%d.%s" % (stamp, tgt)))
            caption = "🔄 اتحول إلى %s" % tgt
        elif action == "compress":
            src = main_file(st)
            out = M.compress(src, params["mb"],
                             os.path.join(outdir, "small_%d%s" % (stamp, out_ext(src))))
            caption = "📉 مضغوط لحجم %s ميجا" % params["mb"]
        elif action == "speed":
            src = main_file(st)
            out = M.speed(src, params["factor"],
                          os.path.join(outdir, "speed_%d%s" % (stamp, out_ext(src))))
            caption = "⏩ السرعة ×%s" % params["factor"]
        elif action == "vertical":
            src = main_file(st)
            if not M.info(src)["has_video"]:
                raise M.MontageError("دي محتاجة فيديو، والملف ده صوت. "
                                     "ابعت فيديو أو استخدم صورة + صوت = فيديو.")
            out = M.vertical(src, os.path.join(outdir, "vert_%d.mp4" % stamp),
                             mode=params.get("mode", "blur"))
            caption = "📱 نسخة 9:16"
        elif action == "title":
            src = main_file(st)
            if not M.info(src)["has_video"]:
                raise M.MontageError("الكارت بيتحط على فيديو، والملف ده صوت. "
                                     "ابعت فيديو أو استخدم صورة + صوت = فيديو.")
            out = M.title(src, params["title"], os.path.join(outdir, "title_%d.mp4" % stamp),
                          subtitle=params.get("subtitle", ""))
            caption = "🏷️ كارت العنوان اتحط"
        elif action == "dup_cut":
            d = params["dup"]
            ext = out_ext(d["src"])
            out = M.cut_repeat(d["src"], d["start2"], d["length"],
                               os.path.join(outdir, "dup_%d%s" % (stamp, ext)))
            caption = "🔁 التكرار اتشال: %s اتقصوا" % M.fmt_time(d["length"])
        elif action == "append":
            main = main_file(st)
            clip = params.get("audio")
            if not main or not clip:
                raise M.MontageError("محتاج ملف ومقطع صوت")
            stats = {}
            out = M.append_audio(main, clip,
                                 os.path.join(outdir, "tail_%d%s" % (stamp, out_ext(main))),
                                 stats=stats)
            caption = "➕ الصوت اتضاف في الآخر"
            g = stats.get("gain_db")
            if g:
                caption += " (اتظبط %+.1f ديسيبل عشان يبقى زي باقي الملف)" % g
        elif action == "subs":
            main = main_file(st)
            srt = params.get("srt")
            if not main or not srt:
                raise M.MontageError("محتاج فيديو وملف ترجمة")
            if not M.info(main)["has_video"]:
                raise M.MontageError("الترجمة بتتحرق على فيديو، والملف ده صوت. "
                                     "ابعت فيديو أو استخدم صورة + صوت = فيديو.")
            out = M.burn_subs(main, srt, os.path.join(outdir, "subs_%d.mp4" % stamp))
            caption = "💬 الترجمة اتحرقت على الفيديو"
        elif action == "mute":
            src = main_file(st)
            out = M.mute(src, os.path.join(outdir, "mute_%d.mp4" % stamp))
            caption = "🔇 الصوت اتكتم"
        elif action == "loud":
            src = main_file(st)
            out = M.loudness(src, os.path.join(outdir, "loud_%d%s" % (stamp, out_ext(src))))
            caption = "🔊 الصوت اتظبط على مستوى يوتيوب (-14 LUFS)"
        elif action == "frame":
            src = main_file(st)
            out = M.frame_at(src, params["at"], os.path.join(outdir, "frame_%d.jpg" % stamp))
            caption = "🖼️ صورة عند %s" % M.fmt_time(params["at"])
        elif action == "resize":
            src = main_file(st)
            out = M.resize(src, os.path.join(outdir, "res_%d.mp4" % stamp),
                           height=params["height"])
            caption = "📐 الجودة بقت %dp" % params["height"]
        elif action == "rotate":
            src = main_file(st)
            out = M.rotate(src, os.path.join(outdir, "rot_%d.mp4" % stamp),
                           degrees=params["degrees"])
            caption = "🔃 اتلف %d درجة" % params["degrees"]
        elif action == "image_audio":
            img = next((f["path"] for f in st["files"] if f["kind"] == "image"), None)
            audio = params.get("audio")
            if not img or not audio:
                raise M.MontageError("محتاج صورة ومقطع صوت")
            out = M.image_audio(img, audio, os.path.join(outdir, "ia_%d.mp4" % stamp))
            caption = "🎞️ صورة + صوت بقت فيديو"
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
    """بيطلب المتغيرات اللي العملية محتاجاها، أو يبدأ على طول."""
    if st["files"] and ensure_files(cid, st) and not st["files"]:
        send(cid, "الملف اللي كان مستني ضاع من السيرفر (إعادة تشغيل). ابعته تاني.")
        return
    if action == "cut":
        st["pending"] = "cut"
        send(cid, "من - إلى؟ مثال: 0:10 - 0:45 أو 10-45 (بالثواني)")
    elif action in ("join", "join_audio", "join_video"):
        if len(st["files"]) < 2:
            st["pending"] = action
            what = {"join": "الملفات", "join_audio": "الملفات (أي صوت أو فيديو)",
                    "join_video": "الفيديوهات"}[action]
            send(cid, "ابعت %s اللي عايز تدمجها، ملف ورا التاني، وبعدين اكتب: تمام" % what)
        else:
            start(cid, action, st, {})
    elif action in ("replace", "mix"):
        main = main_file(st)
        audios = [f for f in st["files"] if f["kind"] == "audio"]
        if not main:
            send(cid, "محتاج ملف الأول. ابعته وبعدين اختار العملية تاني.")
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
    elif action == "dup":
        start(cid, "dup_find", st, {})
    elif action == "append":
        main = main_file(st)
        audios = [f for f in st["files"] if f["kind"] == "audio"]
        if not main:
            send(cid, "محتاج ملف الأول. ابعته وبعدين اختار العملية تاني.")
            return
        if audios:
            start(cid, "append", st, {"audio": audios[-1]["path"]})
        else:
            st["pending"] = "audio_append"
            send(cid, "ابعت المقطع الصوتي اللي عايزه في آخر الملف (mp3 / m4a / voice).")
    elif action == "subs":
        main = main_file(st)
        subs = [f for f in st["files"] if f["kind"] == "subtitle"]
        if not main:
            send(cid, "محتاج فيديو الأول. ابعته وبعدين اختار العملية تاني.")
            return
        if subs:
            start(cid, "subs", st, {"srt": subs[-1]["path"]})
        else:
            st["pending"] = "subs_file"
            send(cid, "ابعت ملف الترجمة (srt) وأنا هحرقه على الصورة.")
    elif action == "mute":
        start(cid, "mute", st, {})
    elif action == "loud":
        start(cid, "loud", st, {})
    elif action == "frame":
        st["pending"] = "frame"
        send(cid, "عند ثانية كام؟ مثال: 12 أو 1:05")
    elif action == "resize":
        st["pending"] = "resize"
        send(cid, "الجودة؟ 480 أو 720 أو 1080")
    elif action == "rotate":
        st["pending"] = "rotate"
        send(cid, "تلف كام درجة؟ 90 أو 180 أو 270")
    elif action == "image_audio":
        img = next((f for f in st["files"] if f["kind"] == "image"), None)
        audios = [f for f in st["files"] if f["kind"] == "audio"]
        if img and audios:
            start(cid, "image_audio", st, {"audio": audios[-1]["path"]})
        elif not img:
            st["pending"] = "image_file"
            send(cid, "ابعت الصورة اللي عايز الفيديو يبقى عليها.")
        else:
            st["pending"] = "audio_image"
            send(cid, "ابعت الصوت اللي هيشتغل مع الصورة.")
    elif action == "info":
        start(cid, "info", st, {})
    elif action == "link":
        send(cid, "ابعت اللينك نفسه (http…) وأنا هنزّله.")
    else:
        send(cid, "اختار عملية من الأزرار.")


def start(cid, action, st, params):
    st["pending"] = None
    save_state()
    send(cid, "⏳ شغال على %s…" % B.get(action, action))
    JOBS.put((cid, action, params))


def on_params(cid, text, st):
    pend = st["pending"]
    try:
        if pend == "dup_yes":
            yes = text.strip().lower()
            if yes in ("اه", "أيوه", "ايوه", "ايوة", "نعم", "تمام", "يلا", "قصه",
                       "اقصه", "قص", "yes", "y", "ok"):
                dup = st["params"].get("dup")
                if not dup:
                    st["pending"] = None
                    save_state()
                    send(cid, "مفيش حاجة مستنية تتقص.")
                    return
                start(cid, "dup_cut", st, {"dup": dup})
            elif yes in ("لا", "لأ", "لاء", "مش", "سيبه", "no", "n"):
                st["pending"] = None
                st["params"].pop("dup", None)
                save_state()
                send(cid, "تمام، سيبته زي ما هو. الملف الأصلي مش اتغير.")
            else:
                send(cid, "اكتب: اه أو لا")
        elif pend == "cut":
            a, b = parse_range(text)
            if b <= a:
                raise M.MontageError("النهاية لازم تكون بعد البداية")
            start(cid, "cut", st, {"start": a, "end": b})
        elif pend in ("join", "join_audio", "join_video"):
            need = 2
            if len(st["files"]) < need:
                send(cid, "لسه محتاج ملفين على الأقل. ابعتهّم.")
                return
            start(cid, pend, st, {})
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
        elif pend == "frame":
            at = M.parse_time(re.findall(r"\d+(?:[.,]\d+)?(?::\d+(?:[.,]\d+)?){0,2}",
                                         text)[0])
            start(cid, "frame", st, {"at": at})
        elif pend == "resize":
            h = int(parse_number(text))
            if h not in (360, 480, 540, 720, 1080, 1440, 2160):
                send(cid, "اختار 480 أو 720 أو 1080 (أو 360/1440/2160).")
                return
            start(cid, "resize", st, {"height": h})
        elif pend == "rotate":
            deg = int(parse_number(text))
            if deg not in (90, 180, 270):
                send(cid, "90 أو 180 أو 270 بس.")
                return
            start(cid, "rotate", st, {"degrees": deg})
        else:
            send(cid, "اختار عملية من الأزرار.")
    except M.MontageError as e:
        send(cid, str(e))


def add_file(cid, st, path, kind, note="", file_id=None):
    st["files"].append({"path": path, "kind": kind, "info": describe(path, kind),
                        "file_id": file_id})
    save_state()
    n = len(st["files"])
    head = "استلمت: %s" % describe(path, kind)
    if n == 1:
        send(cid, head + "\nاختار العملية من الكيبورد 👇")
    else:
        send(cid, head + "\n(عندك %d ملفات مستنية — دمج بياخدهم كلهم بالترتيب)" % n)


def on_file(cid, msg, st):
    if msg.get("video"):
        f, suffix = msg["video"], ".mp4"
    elif msg.get("video_note"):
        f, suffix = msg["video_note"], ".mp4"
    elif msg.get("audio"):
        f = msg["audio"]
        suffix = os.path.splitext(msg["audio"].get("file_name") or "")[1] or ".mp3"
    elif msg.get("voice"):
        f, suffix = msg["voice"], ".ogg"
    elif msg.get("photo"):
        f, suffix = msg["photo"][-1], ".jpg"
    elif msg.get("document"):
        f = msg["document"]
        suffix = os.path.splitext(f.get("file_name") or "")[1] or ".bin"
    else:
        return False
    size = f.get("file_size") or 0
    if size > MAX_IN:
        send(cid, too_big_message())
        return True
    send(cid, "⏳ بنزّل الملف…")
    path, err = download(f["file_id"], cid, suffix)
    if err:
        send(cid, err)
        return True
    kind = kind_of(path)
    add_file(cid, st, path, kind, file_id=f.get("file_id"))
    pend = st["pending"]
    if pend and pend.startswith("audio_"):
        action = pend.split("_", 1)[1]
        if kind == "audio":
            start(cid, action, st, {"audio": path})
        else:
            send(cid, "ده مش ملف صوت. ابعته صوت.")
    elif pend == "subs_file":
        if kind == "subtitle":
            start(cid, "subs", st, {"srt": path})
        else:
            send(cid, "ده مش ملف ترجمة. ابعت ملف بامتداد srt.")
    elif pend == "image_file":
        if kind == "image":
            audios = [f for f in st["files"] if f["kind"] == "audio"]
            if audios:
                start(cid, "image_audio", st, {"audio": audios[-1]["path"]})
            else:
                st["pending"] = "audio_image"
                save_state()
                send(cid, "تمام، ابعت الصوت دلوقتي.")
        else:
            send(cid, "ده مش صورة. ابعتها صورة أو ملف jpg/png.")
    return True


def handle(msg):
    cid = msg["chat"]["id"]
    st = chat_state(cid)
    text = (msg.get("text") or "").strip()
    if on_file(cid, msg, st):
        return
    if not text:
        send(cid, "ابعت فيديو أو صوت أو لينك، أو اختار من الأزرار.")
        return
    low = text.lower()
    if low in ("/start", "/help", B["help"]):
        send(cid, HELP)
        return
    if low in ("/cancel", B["cancel"]):
        clear_chat(cid)
        send(cid, "تم الإلغاء، الملفات اتمسحت. ابعت ملف جديد وقتما تحب.")
        return
    if text.startswith(("http://", "https://")):
        send(cid, "⏳ بنزّل اللينك…")
        JOBS.put((cid, "link", {"url": text}))
        return
    key = LABEL_TO_KEY.get(text)
    if key is None:
        if st["pending"]:
            on_params(cid, text, st)
        else:
            send(cid, "مش فاهم. ابعت ملف أو لينك، أو اختار من الأزرار 👇")
        return
    if key in ("help",):
        send(cid, HELP)
        return
    if key == "cancel":
        clear_chat(cid)
        send(cid, "تم الإلغاء.")
        return
    if key == "link":
        send(cid, "ابعت اللينك نفسه (http…) وأنا هنزّله. مفيش حد للـ20 ميجا هنا.")
        return
    if not st["files"]:
        send(cid, "ابعت الملف الأول، وبعدين اختار العملية 👇")
        return
    ask(cid, key, st)


def main():
    load_state()
    threading.Thread(target=worker, daemon=True).start()
    log("montage v4:", "كشف التكرار، صوت في الآخر، ترجمة، دمج صوت/فيديو، لينك")
    log("work dir:", WORK, "| state:", STATE_FILE, "| base:", BASE)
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
            if not r.get("ok"):
                code = r.get("error_code")
                if code == 409:
                    now = time.time()
                    if now - last_conflict[0] > 60:
                        last_conflict[0] = now
                        log("⚠️ 409: في نسخة تانية من البوت شغالة بنفس التوكن — "
                            "تيليجرام بيوزّع الرسايل بينهم. لازم تفضل نسخة واحدة بس.")
                else:
                    log("poll not ok", str(r)[:200])
                time.sleep(1)
                continue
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
