#!/usr/bin/env python3
"""اختبار شامل لمأوى: بنشغل المشرف الحقيقي على سيرفر تيليجرام وهمي.

بيغطي: الرفض لغير المالك، رفع بوت، قتله وإعادته لوحده، اللوج، الإيقاف،
حلقة الأعطال، حد الذاكرة، حد عدد البوتات الشغالة، الجروبات والقنوات،
الأزرار، وإعادة تشغيل السيرفر نفسه.
"""
from __future__ import annotations

import os
import pathlib
import shutil
import signal
import sqlite3
import subprocess
import sys
import tempfile
import time

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))

from mock_tg import MockTelegram  # noqa: E402

RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> bool:
    RESULTS.append((name, bool(ok), detail))
    print(("PASS  " if ok else "FAIL  ") + name + ("" if ok else f"   [{detail}]"), flush=True)
    return bool(ok)


def wait_until(fn, timeout: float = 20.0, interval: float = 0.15):
    deadline = time.time() + timeout
    while time.time() < deadline:
        value = fn()
        if value:
            return value
        time.sleep(interval)
    return None


def pids_for(entry: str) -> list[int]:
    out = []
    for path in pathlib.Path("/proc").iterdir():
        if not path.name.isdigit():
            continue
        try:
            cmd = (path / "cmdline").read_bytes().decode("utf-8", "replace")
        except OSError:
            continue
        if entry in cmd and "run.py" not in cmd and "run_tests" not in cmd:
            out.append(int(path.name))
    return out


def bot_id(data_dir: pathlib.Path, slug: str) -> int:
    conn = sqlite3.connect(str(data_dir / "maawa.db"))
    try:
        row = conn.execute("SELECT id FROM bots WHERE slug = ?", (slug,)).fetchone()
        return int(row[0]) if row else 0
    finally:
        conn.close()


class Supervisor:
    def __init__(self, mock: MockTelegram, data_dir: pathlib.Path, env_extra: dict | None = None):
        env = dict(os.environ)
        env.update(
            {
                "MAAWA_TG_TOKEN": "123456:TEST-TOKEN",
                "MAAWA_OWNER_ID": "42",
                "MAAWA_TG_BASE": mock.base,
                "MAAWA_DATA": str(data_dir),
                "MAAWA_MAX_RUNNING": "4",
                "MAAWA_MAX_BOTS": "10",
                "MAAWA_MEM_LIMIT_MB": "128",
                "MAAWA_BACKOFF": "1,1",
                "MAAWA_TICK_SECONDS": "1",
                "MAAWA_POLL_TIMEOUT": "1",
                "MAAWA_STABLE_SECONDS": "300",
            }
        )
        env.update(env_extra or {})
        self.mock = mock
        self.log_file = open(data_dir.parent / "supervisor.log", "ab")
        self.proc = subprocess.Popen(
            [sys.executable, str(ROOT / "run.py")],
            cwd=str(ROOT),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=self.log_file,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )

    def wait_ready(self, timeout: float = 20.0) -> bool:
        return bool(wait_until(lambda: any("مأوى اشتغل" in t for t in self.mock.sends()), timeout))

    def stop(self, sig=signal.SIGTERM, timeout: float = 15.0) -> int:
        if self.proc.poll() is None:
            self.proc.send_signal(sig)
        try:
            code = self.proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            code = self.proc.wait(timeout=5)
        self.log_file.close()
        return code


GOOD_BOT = """import time
print("hello from mybot", flush=True)
n = 0
while True:
    n += 1
    if n % 5 == 0:
        print(f"tick {n}", flush=True)
    time.sleep(1)
"""

BAD_BOT = """import sys
print("about to fail", flush=True)
raise SystemExit(3)
"""

HOG_BOT = """import time
print("allocating", flush=True)
blocks = []
while True:
    blocks.append(bytearray(32 * 1024 * 1024))
    print(f"allocated {len(blocks) * 32} MB", flush=True)
    time.sleep(0.1)
"""

NODE_BOT = """setInterval(() => console.log("hello from node"), 1000);
console.log("hello from node");
"""

BASH_BOT = """#!/bin/bash
echo "hello from bash"
while true; do sleep 2; echo "bash tick"; done
"""

SECOND_BOT = """import time
print("second bot alive", flush=True)
while True:
    time.sleep(2)
"""


def main() -> int:
    mock = MockTelegram()
    work = pathlib.Path(tempfile.mkdtemp(prefix="maawa-test-"))
    data_dir = work / "data"
    data_dir.mkdir()

    sup = Supervisor(mock, data_dir)
    try:
        # ---------- 1) الإقلاع ----------
        check("الإقلاع: مأوى بعت رسالة إنه شغال", sup.wait_ready(25))
        mock.push_text("/start", user_id=42, chat_id=42)
        check("المالك: /start بيرد بالترحيب", bool(mock.wait_text("بوت استضافة", timeout=15)))

        # ---------- 2) غير المالك ----------
        before = len(mock.sends())
        mock.push_text("/list", user_id=999, chat_id=999)
        text = mock.wait_text("خاص بصاحبه", timeout=10, chat_id=999)
        check("غير المالك: اترفض", bool(text), "مفيش رسالة رفض")

        # ---------- 3) رفع بوت وتشغيله ----------
        start = len(mock.sends())
        mock.push_document("mybot.py", GOOD_BOT.encode(), user_id=42, chat_id=42)
        text = mock.wait_text("شغلته", timeout=25, start=start)
        check("الرفع: استلم الملف وشغله", bool(text), "مفيش تأكيد تشغيل")
        log_path = data_dir / "bots" / "mybot" / "bot.log"
        got = wait_until(lambda: log_path.exists() and "hello from mybot" in log_path.read_text("utf-8", "replace"), 15)
        check("التشغيل: البوت كتب في اللوجه", bool(got))
        check("التشغيل: العملية عايشة", bool(wait_until(lambda: pids_for("mybot.py"), 10)))

        # ---------- 4) /logs ----------
        start = len(mock.sends())
        mock.push_text("/logs mybot 20", user_id=42, chat_id=42)
        text = mock.wait_text("hello from mybot", timeout=15, start=start)
        check("/logs: رجّع آخر سطور اللوج", bool(text), "اللوج مرجعش")

        # ---------- 5) قتل العملية => رجوع لوحده ----------
        pids = pids_for("mybot.py")
        check("القتل: لقيت عملية البوت", bool(pids), "مفيش عملية")
        start = len(mock.sends())
        if pids:
            os.kill(pids[0], signal.SIGKILL)
        crash_note = mock.wait_text("وقع", timeout=20, start=start)
        check("القتل: المشرف لاحظ وبعت الغلط", bool(crash_note), "مفيش رسالة وقوع")
        back = wait_until(lambda: pids_for("mybot.py") and pids_for("mybot.py")[0] != pids[0], 20)
        check("القتل: البوت رجع لوحده", bool(back), "مرجعش")
        headers = [ln for ln in log_path.read_text("utf-8", "replace").splitlines() if "تشغيل mybot.py" in ln]
        check("القتل: محاولة تانية اتسجلت في اللوج", len(headers) >= 2, f"headers={len(headers)}")

        # ---------- 6) إيقاف وتشغيل ----------
        start = len(mock.sends())
        mock.push_text("/stop mybot", user_id=42, chat_id=42)
        check("/stop: رد بالإيقاف", bool(mock.wait_text("وقفت mybot", timeout=15, start=start)))
        check("/stop: العملية اتقفلت", bool(wait_until(lambda: not pids_for("mybot.py"), 10)))
        start = len(mock.sends())
        mock.push_text("/start mybot", user_id=42, chat_id=42)
        check("/start: رجع شغال", bool(mock.wait_text("اشتغل", timeout=15, start=start)))
        check("/start: العملية موجودة", bool(wait_until(lambda: pids_for("mybot.py"), 10)))

        # ---------- 6ب) Node ----------
        mock.push_document("nodebot.js", NODE_BOT.encode(), user_id=42, chat_id=42)
        node_log = data_dir / "bots" / "nodebot" / "bot.log"
        check(
            "Node: البوت اشتغل",
            bool(wait_until(lambda: node_log.exists() and "hello from node" in node_log.read_text("utf-8", "replace"), 25)),
        )

        # ---------- 6ج) Bash ----------
        mock.push_document("shellbot.sh", BASH_BOT.encode(), user_id=42, chat_id=42)
        bash_log = data_dir / "bots" / "shellbot" / "bot.log"
        check(
            "Bash: البوت اشتغل",
            bool(wait_until(lambda: bash_log.exists() and "hello from bash" in bash_log.read_text("utf-8", "replace"), 25)),
        )

        # ---------- 7) بوت بيفشل => فواصل ثم وقف ----------
        start = len(mock.sends())
        mock.push_document("bad.py", BAD_BOT.encode(), user_id=42, chat_id=42)
        text = mock.wait_text("وقفت المحاولة", timeout=40, start=start)
        check("حلقة الأعطال: وقف بعد محاولات", bool(text), "ماوصلش لوقف المحاولة")
        bad_log = data_dir / "bots" / "bad" / "bot.log"
        attempts = wait_until(
            lambda: bad_log.exists() and bad_log.read_text("utf-8", "replace").count("تشغيل bad.py") >= 3, 20
        )
        check("حلقة الأعطال: 3 محاولات في اللوج (backoff)", bool(attempts))
        start = len(mock.sends())
        mock.push_text("/list", user_id=42, chat_id=42)
        listing = mock.wait_text("bad", timeout=15, start=start)
        check("حلقة الأعطال: /list بيقول واقف", "واقف بعد أعطال" in listing, listing[:120])

        # ---------- 8) حد الذاكرة ----------
        start = len(mock.sends())
        mock.push_document("hog.py", HOG_BOT.encode(), user_id=42, chat_id=42)
        text = mock.wait_any(["وقفت المحاولة", "وقع"], timeout=45, start=start)
        check("حد الذاكرة: البوت اتوقف", bool(text), "مافيش رد")
        hog_log = data_dir / "bots" / "hog" / "bot.log"
        mem_kill = wait_until(
            lambda: hog_log.exists()
            and ("MemoryError" in hog_log.read_text("utf-8", "replace")
                 or "عدّى حد الذاكرة" in hog_log.read_text("utf-8", "replace")),
            20,
        )
        check("حد الذاكرة: اتقتل عند الحد", bool(mem_kill))

        # ---------- 9) حد البوتات الشغالة ----------
        mock.push_document("second.py", SECOND_BOT.encode(), user_id=42, chat_id=42)
        check("بوت تاني: اشتغل", bool(mock.wait_text("second", timeout=20, start=len(mock.sends()) - 40)) or
              bool(wait_until(lambda: pids_for("second.py"), 20)))
        start = len(mock.sends())
        mock.push_text("/start hog", user_id=42, chat_id=42)
        text = mock.wait_text("وصلت للحد", timeout=20, start=start)
        check("حد التشغيل: رفض البوت التالت", bool(text), "مرفضش")

        # ---------- 10) الحذف ----------
        start = len(mock.sends())
        mock.push_text("/delete second", user_id=42, chat_id=42)
        check("/delete: رد بالمسح", bool(mock.wait_text("مسحت", timeout=15, start=start)))
        check("/delete: المجلد اتمسح", not (data_dir / "bots" / "second").exists())

        # ---------- 11) الجروبات ----------
        group_id = -1009876543210
        start = len(mock.sends())
        mock.push_text("/list", user_id=42, chat_id=group_id, chat_type="supergroup", title="جروب")
        check("جروب مش مسموح: رفض", bool(mock.wait_text("مش متسجل", timeout=15, chat_id=group_id)))
        mock.push_text("/allow", user_id=42, chat_id=group_id, chat_type="supergroup", title="جروب")
        check("جروب: /allow سجّله", bool(mock.wait_text("بقى مسموح", timeout=15, chat_id=group_id)))
        start = len(mock.sends(chat_id=group_id))
        mock.push_text("/list", user_id=42, chat_id=group_id, chat_type="supergroup", title="جروب")
        check("جروب مسموح: الأوامر شغالة", bool(mock.wait_text("mybot", timeout=15, chat_id=group_id, start=start)))
        quiet = len(mock.sends(chat_id=group_id))
        mock.push_text("/list", user_id=999, chat_id=group_id, chat_type="supergroup", title="جروب")
        time.sleep(2.0)
        check("جروب مسموح: غريب ممنوع", len(mock.sends(chat_id=group_id)) == quiet, "الغريب أخد رد")

        # ---------- 12) القنوات ----------
        channel_id = -1001122334455
        quiet = len(mock.sends(chat_id=channel_id))
        mock.push_channel_post("/list", chat_id=channel_id)
        time.sleep(2.0)
        check("قناة مش مسموحة: مفيش رد", len(mock.sends(chat_id=channel_id)) == quiet)
        start = len(mock.sends())
        mock.push_text(f"/allow {channel_id}", user_id=42, chat_id=42)
        check("قناة: /allow بالايدي", bool(mock.wait_text("بقى مسموح", timeout=15, start=start)))
        mock.push_channel_post("/list", chat_id=channel_id)
        check("قناة مسموحة: رد في القناة", bool(mock.wait_text("mybot", timeout=15, chat_id=channel_id)))

        # ---------- 13) الأزرار ----------
        mid = bot_id(data_dir, "mybot")
        mock.push_callback(f"l:{mid}", user_id=42, chat_id=42)
        edited = wait_until(lambda: [t for t in mock.edits() if "hello from mybot" in t], 15)
        check("الزرار: زر اللوج رجّع اللوج", bool(edited))
        quiet = len(mock.sends())
        mock.push_callback(f"s:{mid}", user_id=999, chat_id=999)
        time.sleep(1.5)
        check("الزرار: غير المالك ممنوع", len(mock.sends()) == quiet, "غريب قدر يضغط")

        # ---------- 14) إعادة تشغيل السيرفر ----------
        check("قبل الريستارت: mybot شغال", bool(pids_for("mybot.py")))
        before_pids = pids_for("mybot.py")
        code = sup.stop(signal.SIGTERM)
        check("إيقاف السيرفر: خرج كود 0", code == 0, f"code={code}")
        gone = wait_until(lambda: not pids_for("mybot.py"), 15)
        check("إيقاف السيرفر: عمليات البوتات اتقفلت", bool(gone))

        sup2 = Supervisor(mock, data_dir)
        try:
            boot = mock.wait_text("مأوى اشتغل", timeout=25, start=len(mock.sends()) - 5)
            check("ريستارت: المشرف رجع", bool(boot))
            back = wait_until(lambda: pids_for("mybot.py"), 25)
            check("ريستارت: البوت رجع لوحده", bool(back) and back != before_pids, "مرجعش")
            boot_text = mock.wait_text("بوتات شغالة", timeout=15, start=len(mock.sends()) - 10)
            check(
                "ريستارت: الرسالة بتقول كام بوت رجع",
                "بوتات شغالة:" in boot_text and "من 4" in boot_text,
                boot_text[:100],
            )
            headers = [ln for ln in log_path.read_text("utf-8", "replace").splitlines() if "تشغيل mybot.py" in ln]
            check("ريستارت: محاولة جديدة في اللوج", len(headers) >= 3, f"headers={len(headers)}")
            bad_running = bool(pids_for("bad.py"))
            check("ريستارت: اللي كان واقف فضل واقف", not bad_running)
        finally:
            sup2.stop(signal.SIGTERM)
    finally:
        try:
            sup.stop(signal.SIGTERM)
        except Exception:
            pass
        mock.stop()

    passed = sum(1 for _, ok, _ in RESULTS if ok)
    total = len(RESULTS)
    print(f"\n{passed}/{total} نجحوا")
    failures = [name for name, ok, _ in RESULTS if not ok]
    if failures:
        print("فشل: " + " | ".join(failures))
    shutil.rmtree(work, ignore_errors=True)
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
