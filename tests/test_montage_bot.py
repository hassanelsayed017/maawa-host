#!/usr/bin/env python3
"""اختبار البوت من برّه: بنشغّل bot.py على سيرفر تيليجرام وهمي.

السيرفر الوهمي بيتكلم بنفس شكل Bot API الحقيقي (POST للطلبات، GET للـgetUpdates
ولتنزيل الملفات)، فبيختبر نفس المسار اللي بيشتغل عليه البوت فعلًا.

    python3 tests/test_montage_bot.py
"""
from __future__ import annotations

import http.server
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "bots" / "montage"))

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append((name, bool(ok), detail))
    print(("PASS  " if ok else "FAIL  ") + name + ("" if ok else "   [%s]" % detail),
          flush=True)


class FakeTG:
    """سيرفر تيليجرام وهمي."""

    def __init__(self):
        self.lock = threading.Lock()
        self.updates = []
        self.calls = []
        self.files = {}          # file_path -> bytes
        self.file_ids = {}       # file_id -> file_path
        self._update_id = 1
        self._msg_id = 500
        self._file_seq = 1
        self.conflict_next = 0
        fake = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *_a):
                return

            def _json(self, obj, code=200):
                body = json.dumps(obj).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                parsed = urllib.parse.urlparse(self.path)
                if parsed.path.startswith("/page/"):
                    body = b"<html><body><h1>not a file</h1></body></html>"
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                if parsed.path.startswith("/file/"):
                    remote = urllib.parse.unquote(parsed.path[len("/file/"):])
                    data = fake.files.get(remote)
                    if data is None:
                        self.send_error(404)
                        return
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                    return
                method = parsed.path.strip("/").split("/")[-1]
                params = {k: v[0] for k, v in urllib.parse.parse_qs(parsed.query).items()}
                res = fake.handle(method, params, b"")
                if isinstance(res, tuple) and res and res[0] == "err":
                    self._json(res[1], res[2])
                else:
                    self._json({"ok": True, "result": res})

            def do_POST(self):
                method = self.path.strip("/").split("/")[-1]
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) if length else b""
                ctype = self.headers.get("Content-Type") or ""
                params = {}
                if "json" in ctype:
                    try:
                        params = json.loads(raw or b"{}")
                    except ValueError:
                        params = {}
                elif "form-urlencoded" in ctype:
                    params = {k: v[0] for k, v in
                              urllib.parse.parse_qs(raw.decode("utf-8", "replace")).items()}
                else:                       # multipart: نلقط الكابشن وبس
                    m = re.search(rb'name="caption"\r\n\r\n(.*?)\r\n--', raw, re.S)
                    if m:
                        params["caption"] = m.group(1).decode("utf-8", "replace")
                self._json({"ok": True, "result": fake.handle(method, params, raw)})

        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.httpd.daemon_threads = True
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    @property
    def base(self):
        return "http://127.0.0.1:%d" % self.port

    def stop(self):
        self.httpd.shutdown()

    def handle(self, method, params, raw):
        with self.lock:
            self.calls.append({"method": method, "params": params})
            if method == "getMe":
                return {"id": 1, "is_bot": True, "username": "montage_test_bot"}
            if method == "getUpdates":
                if self.conflict_next > 0:
                    self.conflict_next -= 1
                    return ("err", {"ok": False, "error_code": 409,
                                    "description": "Conflict: terminated by other getUpdates"},
                            409)
                off = int(params.get("offset") or 0)
                ready = [u for u in self.updates if u["update_id"] >= off]
                if not ready:
                    time.sleep(0.1)
                return ready
            if method == "sendMessage":
                self._msg_id += 1
                return {"message_id": self._msg_id, "text": params.get("text", "")}
            if method == "getFile":
                remote = self.file_ids.get(str(params.get("file_id")))
                if not remote:
                    return {"file_id": None}
                return {"file_path": remote, "file_size": len(self.files[remote])}
            return True

    def _push(self, msg):
        with self.lock:
            self._msg_id += 1
            msg["message_id"] = self._msg_id
            msg["date"] = int(time.time())
            self.updates.append({"update_id": self._update_id, "message": msg})
            self._update_id += 1

    def push_text(self, text, chat_id=42):
        self._push({"from": {"id": chat_id, "first_name": "Hassan"},
                    "chat": {"id": chat_id, "type": "private"}, "text": text})

    def push_document(self, filename, data, chat_id=42):
        with self.lock:
            self._file_seq += 1
            remote = "documents/%d/%s" % (self._file_seq, filename)
            fid = "file-%d" % self._file_seq
            self.files[remote] = data
            self.file_ids[fid] = remote
        self._push({"from": {"id": chat_id, "first_name": "Hassan"},
                    "chat": {"id": chat_id, "type": "private"},
                    "document": {"file_id": fid, "file_name": filename,
                                 "file_size": len(data)}})

    def methods(self):
        with self.lock:
            return [c["method"] for c in self.calls]

    def texts(self, chat_id=None):
        with self.lock:
            return [str(c["params"].get("text") or "") for c in self.calls
                    if c["method"] == "sendMessage"]

    def wait_text(self, needle, timeout=30.0, start=0):
        end = time.time() + timeout
        while time.time() < end:
            for t in self.texts()[start:]:
                if needle in t:
                    return t
            time.sleep(0.1)
        return ""

    def wait_new(self, start, needle, timeout=40.0):
        """بيستنى نص أو كابشن ملف جديد فيه الكلمة."""
        end = time.time() + timeout
        while time.time() < end:
            with self.lock:
                for c in self.calls[start:]:
                    body = str(c["params"].get("text") or c["params"].get("caption") or "")
                    if needle in body:
                        return body
            time.sleep(0.1)
        return ""


def make_media(tmp):
    import montage as M
    out = {}
    out["video"] = os.path.join(tmp, "v.mp4")
    subprocess.run([M.FFMPEG, "-y", "-v", "error", "-f", "lavfi",
                    "-i", "testsrc2=size=320x240:rate=15:duration=3",
                    "-f", "lavfi", "-i", "sine=frequency=440:duration=3",
                    "-map", "0:v", "-map", "1:a", "-c:v", "libx264", "-preset",
                    "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac",
                    "-b:a", "96k", out["video"]], check=True)
    out["audio"] = os.path.join(tmp, "a.mp3")
    subprocess.run([M.FFMPEG, "-y", "-v", "error", "-f", "lavfi",
                    "-i", "sine=frequency=330:duration=3", "-c:a", "libmp3lame",
                    out["audio"]], check=True)
    out["srt"] = os.path.join(tmp, "s.srt")
    with open(out["srt"], "w", encoding="utf-8") as f:
        f.write("1\n00:00:00,300 --> 00:00:02,000\nبسم الله الرحمن الرحيم\n")
    out["image"] = os.path.join(tmp, "i.jpg")
    subprocess.run([M.FFMPEG, "-y", "-v", "error", "-f", "lavfi",
                    "-i", "color=c=0x334455:s=320x240:d=1", "-frames:v", "1",
                    out["image"]], check=True)
    return out


def main():
    tmp = tempfile.mkdtemp(prefix="montage-bot-test-")
    media = make_media(tmp)
    botdir = os.path.join(tmp, "montage")
    shutil.copytree(str(ROOT / "bots" / "montage"), botdir,
                    ignore=shutil.ignore_patterns("work", "logs", "state.json",
                                                  "__pycache__", "token.txt"))
    tg = FakeTG()
    workdir = os.path.join(tmp, "montage-work")          # زي MONTAGE_WORK=/tmp/montage
    tmpdir = os.path.join(tmp, "tmp")
    os.makedirs(workdir, exist_ok=True)
    os.makedirs(tmpdir, exist_ok=True)
    env = dict(os.environ, MONTAGE_TOKEN="t0k",
               MONTAGE_API=tg.base + "/bot" + "t0k" + "/",
               MONTAGE_FILE_API=tg.base + "/file/",
               MONTAGE_WORK=workdir, TMPDIR=tmpdir)

    def start_bot():
        # نفس شكل المشرف: cwd = مجلد البوت، وحد حجم ملف 64 ميجا (RLIMIT_FSIZE)
        return subprocess.Popen(
            ["bash", "-c", "ulimit -f 65536 2>/dev/null; exec %s %s"
             % (sys.executable, os.path.join(botdir, "bot.py"))],
            cwd=botdir, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True)

    proc = start_bot()
    try:
        time.sleep(1.5)

        # 1) المساعدة
        tg.push_text("❓ مساعدة", chat_id=101)
        t = tg.wait_text("قص مقطع", timeout=20)
        check("زرار المساعدة بيرد بكل الأوامر",
              "دمج صوت" in t and "كشف التكرار" in t and "ترجمة على الفيديو" in t,
              t[:60])

        # 2) صوت + قص مقطع
        tg.push_document("a.mp3", open(media["audio"], "rb").read(), chat_id=102)
        tg.wait_text("استلمت", timeout=20)
        tg.push_text("✂️ قص مقطع", chat_id=102)
        t = tg.wait_text("من - إلى", timeout=20)
        check("قص مقطع بيسأل عن الوقت", bool(t), "مردش")
        n0 = len(tg.methods())
        tg.push_text("0:00.5 - 0:01.5", chat_id=102)
        t = tg.wait_new(n0, "مقصوص", timeout=50)
        check("قص مقطع اشتغل على ملف صوت وطلّع صوت",
              bool(t) and "sendAudio" in tg.methods()[n0:], t[:60] or "مبعتش")

        # 3) فيديو + معلومات
        tg.push_document("v.mp4", open(media["video"], "rb").read(), chat_id=103)
        tg.wait_text("استلمت", timeout=20)
        n0 = len(tg.methods())
        tg.push_text("📋 معلومات الملف", chat_id=103)
        t = tg.wait_new(n0, "صوت:", timeout=20)
        check("معلومات الملف بتطلع التفاصيل", "صوت:" in t and "320x240" in t, t[:60])

        # 4) كشف التكرار على فيديو مفيهوش تكرار
        tg.push_document("v2.mp4", open(media["video"], "rb").read(), chat_id=104)
        tg.wait_text("استلمت", timeout=20)
        n0 = len(tg.methods())
        tg.push_text("🔁 كشف التكرار", chat_id=104)
        t = tg.wait_new(n0, "ملقيتش تكرار", timeout=50)
        check("كشف التكرار بيرد لما مفيش تكرار", bool(t), "مردش")

        # 5) ترجمة على الفيديو
        tg.push_document("v3.mp4", open(media["video"], "rb").read(), chat_id=105)
        tg.wait_text("استلمت", timeout=20)
        tg.push_document("s.srt", open(media["srt"], "rb").read(), chat_id=105)
        tg.wait_text("ملف ترجمة", timeout=20)
        n0 = len(tg.methods())
        tg.push_text("💬 ترجمة على الفيديو", chat_id=105)
        t = tg.wait_new(n0, "الترجمة اتحرقت", timeout=50)
        check("الترجمة اتحرقت على الفيديو من البوت",
              bool(t) and "sendVideo" in tg.methods()[n0:], t[:60] or "مبعتش")

        # 6) دمج فيديو بمقطع واحد: بيطلب التاني
        tg.push_document("v4.mp4", open(media["video"], "rb").read(), chat_id=106)
        tg.wait_text("استلمت", timeout=20)
        n0 = len(tg.methods())
        tg.push_text("🎬 دمج فيديو", chat_id=106)
        t = tg.wait_new(n0, "ابعت الفيديوهات", timeout=20)
        check("دمج فيديو بيطلب ملف تاني", bool(t), "مردش")

        # 7) لينك: تحميل ملف من غير حد الـ20 ميجا
        with open(media["audio"], "rb") as f:
            data = f.read()
        tg.files["documents/link/a.mp3"] = data
        n0 = len(tg.methods())
        tg.push_text("%s/file/documents/link/a.mp3" % tg.base, chat_id=107)
        t = tg.wait_new(n0, "نزّلت الملف", timeout=30)
        check("اللينك بيتنزّل ويتحول لملف", bool(t), "مردش")

        # 7ب) لينك صفحة ويب مش ملف: رسالة واضحة
        n0 = len(tg.methods())
        tg.push_text("%s/page/watch?v=1" % tg.base, chat_id=110)
        t = tg.wait_new(n0, "صفحة ويب مش ملف", timeout=30)
        check("لينك صفحة ويب: بيقول له إنه مش ملف", bool(t), "مردش")

        # 8) صورة + صوت = فيديو
        tg.push_document("i.jpg", open(media["image"], "rb").read(), chat_id=108)
        tg.wait_text("استلمت", timeout=20)
        tg.push_document("a2.mp3", open(media["audio"], "rb").read(), chat_id=108)
        tg.wait_text("عندك 2", timeout=20)
        n0 = len(tg.methods())
        tg.push_text("🎞️ صورة + صوت = فيديو", chat_id=108)
        t = tg.wait_new(n0, "بقت فيديو", timeout=50)
        check("صورة + صوت طلّعوا فيديو",
              bool(t) and "sendVideo" in tg.methods()[n0:], t[:60] or "مبعتش")

        # 9) عملية محتاجة فيديو على ملف صوت: بيقول له بصراحة
        tg.push_document("a3.mp3", open(media["audio"], "rb").read(), chat_id=109)
        tg.wait_text("استلمت", timeout=20)
        n0 = len(tg.methods())
        tg.push_text("📱 نسخة 9:16", chat_id=109)
        tg.wait_new(n0, "1 = قص من النص", timeout=15)
        n1 = len(tg.methods())
        tg.push_text("2", chat_id=109)
        t = tg.wait_new(n1, "محتاجة فيديو", timeout=40)
        check("عملية محتاجة فيديو على صوت: رسالة واضحة", bool(t), "مردش")
        # 10) السيرفر بيعيد التشغيل: مجلد الملفات المؤقت بيتمسح والملف لازم يرجع
        tg.push_document("v5.mp4", open(media["video"], "rb").read(), chat_id=111)
        tg.wait_text("استلمت", timeout=20)
        proc.terminate()
        proc.wait(timeout=10)
        shutil.rmtree(workdir, ignore_errors=True)      # زي ما /tmp بيتمسح مع إعادة النشر
        os.makedirs(workdir, exist_ok=True)
        proc = start_bot()
        time.sleep(2)
        n0 = len(tg.methods())
        tg.push_text("🔃 تدوير الفيديو", chat_id=111)
        tg.wait_new(n0, "كام درجة", timeout=25)
        n1 = len(tg.methods())
        tg.push_text("90", chat_id=111)
        t = tg.wait_new(n1, "اتلف 90 درجة", timeout=90)
        check("بعد إعادة تشغيل السيرفر: نزّل الملف تاني واشتغل عليه",
              bool(t) and "sendVideo" in tg.methods()[n1:], t[:60] or "مبعتش فيديو")

        # 11) 409 (نسخة تانية بتسحب نفس التوكن) لازم يتسجل في اللوج
        tg.conflict_next = 3
        time.sleep(3)
        tg.push_text("❓ مساعدة", chat_id=112)
        tg.wait_new(len(tg.methods()), "قص مقطع", timeout=20)
    finally:
        proc.terminate()
        try:
            out = proc.communicate(timeout=10)[0]
        except subprocess.TimeoutExpired:
            proc.kill()
            out = ""
        tg.stop()
        check("تحذير 409 (نسخة تانية) بيتسجل في اللوج", "409" in (out or ""),
              "مفيش تحذير في اللوج")
        if [r for r in RESULTS if not r[1]]:
            print("\n--- آخر مخرجات البوت ---")
            print("\n".join((out or "").strip().splitlines()[-20:]))
    bad = [r for r in RESULTS if not r[1]]
    print("\n%d اختبار، %d نجحوا، %d فشلوا"
          % (len(RESULTS), len(RESULTS) - len(bad), len(bad)))
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
