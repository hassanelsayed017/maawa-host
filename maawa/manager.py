"""إدارة العمليات: تشغيل بوتات، مراقبتها، إعادتها لو وقعت، وحدود الموارد."""
from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional

from . import runtime as runtimes


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def host_memory() -> tuple[int, int]:
    """(المتاح ميجا، الإجمالي ميجا) من /proc/meminfo."""
    total = available = 0
    try:
        with open("/proc/meminfo", "r", encoding="utf-8") as fh:
            for line in fh:
                if line.startswith("MemTotal:"):
                    total = int(line.split()[1]) // 1024
                elif line.startswith("MemAvailable:"):
                    available = int(line.split()[1]) // 1024
    except (OSError, ValueError, IndexError):
        pass
    return available, total


def read_rss_mb(pid: int) -> float:
    """الذاكرة الفعلية للعملية من /proc (لينكس)."""
    try:
        with open(f"/proc/{pid}/status", "r", encoding="utf-8") as fh:
            for line in fh:
                if line.startswith("VmRSS:"):
                    return int(line.split()[1]) / 1024.0
    except (OSError, ValueError, IndexError):
        pass
    return 0.0


class Proc:
    """عملية بوت شغالة عندنا."""

    __slots__ = ("popen", "started_at", "log_path", "bot_id", "killed_for")

    def __init__(self, popen: subprocess.Popen, log_path: Path, bot_id: int) -> None:
        self.popen = popen
        self.started_at = time.time()
        self.log_path = log_path
        self.bot_id = bot_id
        self.killed_for: Optional[str] = None

    @property
    def pid(self) -> int:
        return int(self.popen.pid or 0)

    def alive(self) -> bool:
        return self.popen.poll() is None


class Manager:
    def __init__(self, cfg, store, notify: Callable[[str], None]) -> None:
        self.cfg = cfg
        self.store = store
        self.notify = notify
        self._lock = threading.RLock()
        self._procs: dict[int, Proc] = {}
        self._next_start: dict[int, float] = {}
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    # ---------- مسارات ----------
    def bot_dir(self, bot: dict) -> Path:
        return self.cfg.bots_dir / bot["slug"]

    def log_path(self, bot: dict) -> Path:
        return self.bot_dir(bot) / "bot.log"

    def _interpreter(self, bot_dir: Path) -> str:
        venv = bot_dir / ".venv" / "bin" / "python"
        if venv.exists():
            return str(venv)
        return sys.executable

    # ---------- حالة ----------
    def alive_count(self) -> int:
        with self._lock:
            return sum(1 for p in self._procs.values() if p.alive())

    def proc(self, bot_id: int) -> Optional[Proc]:
        with self._lock:
            return self._procs.get(bot_id)

    def info(self, bot: dict) -> dict:
        proc = self.proc(bot["id"])
        if proc and proc.alive():
            return {
                "running": True,
                "pid": proc.pid,
                "uptime": int(time.time() - proc.started_at),
                "rss_mb": read_rss_mb(proc.pid),
                "status": "running",
            }
        return {"running": False, "pid": None, "uptime": 0, "rss_mb": 0.0, "status": bot["status"]}

    # ---------- تشغيل ----------
    def start(self, bot: dict, quiet: bool = False) -> tuple[bool, str]:
        with self._lock:
            proc = self._procs.get(bot["id"])
            if proc and proc.alive():
                return True, f"{bot['name']} شغال اصلا."
            if self.alive_count() >= self.cfg.max_running:
                return False, (
                    f"وصلت للحد: {self.cfg.max_running} بوتات شغالة في نفس الوقت.\n"
                    "وقف واحد الاول (/stop) وبعدين شغل التاني."
                )
            room, message = self._has_room()
            if not room:
                return False, message
            ok, message = self._spawn(bot)
            if ok:
                self.store.update_bot(bot["id"], desired="running", status="running", last_error=None)
            return ok, message

    def _has_room(self) -> tuple[bool, str]:
        """نتأكد إن السيرفر عنده ذاكرة كفاية قبل ما نشغل بوت جديد."""
        available, total = host_memory()
        if total == 0:
            return True, ""  # مش لينكس أو /proc مش متاح
        need = self.cfg.mem_limit_mb + 192  # هامش للمشرف نفسه والنظام
        if available < need:
            return False, (
                f"ذاكرة السيرفر مش كفاية دلوقتي: فاضي {available} ميجا من {total}، "
                f"والبوت محتاج حوالي {need} ميجا (حد البوت {self.cfg.mem_limit_mb} + هامش).\n"
                "وقف بوت شغال (/stop) أو قلّل MAAWA_MEM_LIMIT_MB في الإعدادات."
            )
        return True, ""

    def _rotate_log(self, bot_dir: Path) -> None:
        log = bot_dir / "bot.log"
        try:
            if log.exists() and log.stat().st_size > self.cfg.log_max_bytes:
                backup = bot_dir / "bot.log.1"
                if backup.exists():
                    backup.unlink()
                log.rename(backup)
        except OSError:
            pass

    def _child_env(self, bot_dir: Path) -> dict:
        env = {
            k: v
            for k, v in os.environ.items()
            if k not in {"MAAWA_TG_TOKEN", "MAAWA_OWNER_ID", "MAAWA_TG_BASE"}
        }
        env["HOME"] = str(bot_dir)
        env["PYTHONUNBUFFERED"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        env["TMPDIR"] = str(bot_dir / "tmp")
        env.setdefault("PATH", "/usr/local/bin:/usr/bin:/bin")
        manifest = bot_dir / "maawa.json"
        if manifest.exists():
            try:
                data = json.loads(manifest.read_text(encoding="utf-8"))
                for key, value in (data.get("env") or {}).items():
                    env[str(key)] = str(value)
            except (OSError, ValueError, AttributeError):
                pass
        (bot_dir / "tmp").mkdir(exist_ok=True)
        return env

    def _env_with_limits(self, bot_dir: Path, runtime: str) -> dict:
        env = self._child_env(bot_dir)
        env.update(runtimes.child_env_extra(runtime, self.cfg.mem_limit_mb))
        return env

    # اللغات اللي بتحجز مساحة عنوان كبيرة (V8 / JVM / Go runtime) مينفعش نحط عليها RLIMIT_AS
    BIG_ADDRESS_SPACE = {"node", "go", "java"}

    def _limits(self, runtime: str) -> Callable[[], None]:
        mem = self.cfg.mem_limit_mb * 1024 * 1024
        fsize = self.cfg.file_size_limit_mb * 1024 * 1024
        hard_as = runtime not in self.BIG_ADDRESS_SPACE

        def apply() -> None:
            import resource

            limits = [
                (resource.RLIMIT_FSIZE, fsize),
                (resource.RLIMIT_NOFILE, 256),
                (resource.RLIMIT_CORE, 0),
            ]
            if hard_as:
                limits.insert(0, (resource.RLIMIT_AS, mem))
            for limit, value in limits:
                try:
                    resource.setrlimit(limit, (value, value))
                except (ValueError, OSError):
                    pass

        return apply

    def _spawn(self, bot: dict) -> tuple[bool, str]:
        # حارس: مستحيل نشغل نسختين من نفس البوت
        existing = self._procs.get(bot["id"])
        if existing and existing.alive():
            return True, f"{bot['name']} شغال اصلا (pid {existing.pid})."
        bot_dir = self.bot_dir(bot)
        entry = bot_dir / bot["entry"]
        if not entry.exists():
            self.store.update_bot(
                bot["id"], desired="stopped", status="stopped", last_error="ملف التشغيل مش موجود"
            )
            return False, f"ملف التشغيل ({bot['entry']}) مش موجود في مجلد {bot['slug']}."

        self._rotate_log(bot_dir)
        log_path = self.log_path(bot)
        attempt = int(bot.get("crash_count") or 0) + 1
        try:
            with open(log_path, "a", encoding="utf-8") as fh:
                lang = runtimes.LABELS.get(str(bot.get("runtime") or "python"), "")
                fh.write(
                    f"\n[maawa] {now_iso()} تشغيل {bot['entry']} [{lang}] (محاولة {attempt})\n"
                )
        except OSError as exc:
            return False, f"مش قادر أكتب اللوج: {exc}"

        runtime = str(bot.get("runtime") or "python")
        ok, version = runtimes.probe(runtime)
        if not ok:
            label = runtimes.LABELS.get(runtime, runtime)
            self.store.update_bot(bot["id"], status="stopped", last_error=f"{label}: {version}")
            return False, f"{label} مش متاح على السيرفر ({version})."

        if self.cfg.install_deps:
            deps_ok, deps_msg = runtimes.install_deps(runtime, bot_dir, log_path, self.cfg.build_timeout)
            if not deps_ok:
                with open(log_path, "a", encoding="utf-8") as fh:
                    fh.write(f"\n[maawa] {deps_msg}\n")
        built, build_msg = runtimes.build(runtime, bot_dir, bot["entry"], log_path, self.cfg.build_timeout)
        if not built:
            self.store.update_bot(bot["id"], status="stopped", last_error=build_msg)
            return False, build_msg

        command = runtimes.run_command(runtime, bot_dir, bot["entry"], self.cfg.mem_limit_mb)
        log_fh = open(log_path, "ab", buffering=0)
        try:
            popen = subprocess.Popen(
                command,
                cwd=str(bot_dir),
                env=self._env_with_limits(bot_dir, runtime),
                stdin=subprocess.DEVNULL,
                stdout=log_fh,
                stderr=subprocess.STDOUT,
                start_new_session=True,
                preexec_fn=self._limits(runtime),
                close_fds=True,
            )
        except OSError as exc:
            log_fh.close()
            self.store.update_bot(bot["id"], status="stopped", last_error=str(exc))
            return False, f"مش قادر أشغل العملية: {exc}"
        log_fh.close()

        with self._lock:
            self._procs[bot["id"]] = Proc(popen, log_path, bot["id"])
            self._next_start.pop(bot["id"], None)
        return True, f"{bot['name']} اشتغل (pid {popen.pid})."

    # ---------- إيقاف ----------
    def _terminate(self, proc: Proc, timeout: float = 6.0) -> int:
        if not proc.alive():
            return int(proc.popen.returncode or 0)
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
        except (ProcessLookupError, PermissionError, OSError):
            try:
                proc.popen.terminate()
            except OSError:
                pass
        deadline = time.time() + timeout
        while time.time() < deadline:
            if not proc.alive():
                return int(proc.popen.returncode or 0)
            time.sleep(0.1)
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        except (ProcessLookupError, PermissionError, OSError):
            try:
                proc.popen.kill()
            except OSError:
                pass
        try:
            proc.popen.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass
        return int(proc.popen.returncode or -9)

    def stop(self, bot: dict) -> tuple[bool, str]:
        with self._lock:
            self.store.update_bot(bot["id"], desired="stopped", status="stopped")
            self._next_start.pop(bot["id"], None)
            proc = self._procs.pop(bot["id"], None)
        if proc:
            self._terminate(proc)
            return True, f"وقفت {bot['name']}."
        return True, f"{bot['name']} كان واقف اصلا."

    def restart(self, bot: dict) -> tuple[bool, str]:
        with self._lock:
            proc = self._procs.pop(bot["id"], None)
        if proc:
            self._terminate(proc)
        self.store.update_bot(bot["id"], crash_count=0, status="stopped", desired="stopped")
        fresh = self.store.bot(bot["id"]) or bot
        ok, message = self.start(fresh)
        if ok:
            return True, f"عملت إعادة تشغيل لـ {bot['name']}.\n{message}"
        return False, message

    def delete(self, bot: dict) -> tuple[bool, str]:
        self.stop(bot)
        bot_dir = self.bot_dir(bot)
        try:
            if bot_dir.exists():
                shutil.rmtree(bot_dir)
        except OSError as exc:
            return False, f"مسحت البوت من القايمة بس المجلد مش اتمسح: {exc}"
        self.store.delete_bot(bot["id"])
        with self._lock:
            self._next_start.pop(bot["id"], None)
        return True, f"مسحت {bot['name']} وكل ملفاته."

    # ---------- لوج ----------
    def tail(self, bot: dict, lines: int = 40) -> str:
        path = self.log_path(bot)
        try:
            with open(path, "rb") as fh:
                fh.seek(0, os.SEEK_END)
                size = fh.tell()
                fh.seek(max(0, size - 128 * 1024))
                data = fh.read().decode("utf-8", "replace")
        except OSError:
            return "(مفيش لوج لسه)"
        rows = data.splitlines()[-max(1, lines):]
        text = "\n".join(rows).strip()
        return text or "(اللوج فاضي)"

    # ---------- الإشراف ----------
    def start_all(self) -> int:
        """بعد ما السيرفر يقوم: رجّع كل بوت المفروض يشتغل."""
        started = 0
        for bot in self.store.bots():
            if bot["desired"] != "running":
                continue
            self.store.update_bot(bot["id"], crash_count=0, status="starting")
            fresh = self.store.bot(bot["id"]) or bot
            ok, _ = self.start(fresh, quiet=True)
            if ok:
                started += 1
        return started

    def start_supervisor(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="maawa-supervisor", daemon=True)
        self._thread.start()

    def _loop(self) -> None:
        while not self._stop.wait(self.cfg.tick_seconds):
            try:
                self.tick()
            except Exception as exc:  # الإشراف مايقفش بسبب غلطة
                print(f"[maawa] supervisor error: {exc}", file=sys.stderr)

    def tick(self) -> None:
        now = time.time()
        notes: list[str] = []
        with self._lock:
            # 1) شوف العمليات اللي ماتت أو عدّت حدودها
            for bot_id, proc in list(self._procs.items()):
                bot = self.store.bot(bot_id)
                if proc.alive():
                    if bot and bot["desired"] == "running":
                        rss = read_rss_mb(proc.pid)
                        if rss > self.cfg.mem_limit_mb:
                            proc.killed_for = (
                                f"عدّى حد الذاكرة: {rss:.0f} ميجا (الحد {self.cfg.mem_limit_mb})"
                            )
                            self._terminate(proc, timeout=3)
                    continue

                self._procs.pop(bot_id, None)
                if not bot or bot["desired"] != "running":
                    continue
                code = int(proc.popen.returncode or 0)
                reason = proc.killed_for
                note = self._handle_exit(bot, proc, code, now, reason)
                if note:
                    notes.append(note)

            # 2) شغّل اللي دوره جاء
            for bot in self.store.bots():
                if bot["desired"] != "running" or bot["id"] in self._procs:
                    continue
                if bot["status"] == "crashloop":
                    continue
                if self._next_start.get(bot["id"], 0) > now:
                    continue
                if self.alive_count() >= self.cfg.max_running:
                    continue
                self._spawn(bot)

        for note in notes:
            try:
                self.notify(note)
            except Exception as exc:
                print(f"[maawa] notify error: {exc}", file=sys.stderr)

    def _handle_exit(
        self, bot: dict, proc: Proc, code: int, now: float, reason: Optional[str]
    ) -> Optional[str]:
        uptime = int(now - proc.started_at)
        if uptime >= self.cfg.stable_seconds:
            crash_count = 1  # كان شغال كويس، ابدأ العد من جديد
        else:
            crash_count = int(bot["crash_count"] or 0) + 1

        why = reason or f"خرج بكود {code}"
        error = f"{why} بعد {uptime} ثانية"
        tail = self.tail(bot, 12)

        if crash_count > self.cfg.max_crash_attempts:
            self.store.update_bot(
                bot["id"],
                desired="stopped",
                status="crashloop",
                crash_count=crash_count,
                last_error=error,
            )
            return (
                f"⛔️ {bot['name']}: وقع {crash_count} مرات ورا بعض، فوقفت المحاولة عشان ما يلفّش على الفاضي.\n"
                f"السبب: {error}\n\nآخر سطور اللوج:\n{tail}\n\n"
                f"صلّح الملفات وابعت /start {bot['slug']}."
            )

        delay = self.cfg.backoff[min(crash_count, len(self.cfg.backoff)) - 1]
        self.store.update_bot(
            bot["id"], status="restarting", crash_count=crash_count, last_error=error
        )
        self._next_start[bot["id"]] = now + delay
        return (
            f"⚠️ {bot['name']} وقع: {error}.\n"
            f"هجرّبه تاني بعد {delay} ثانية (محاولة {crash_count + 1}).\n\n{tail}"
        )

    def shutdown(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=5)
        with self._lock:
            procs = list(self._procs.values())
            self._procs.clear()
        for proc in procs:
            self._terminate(proc, timeout=4)
