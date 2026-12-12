"""طبقة تيليجرام: الأوامر، رفع الملفات، والأزرار — شغالة في الخاص والجروبات والقنوات."""
from __future__ import annotations

import json
import os
import platform
import re
import shutil
import signal
import sys
import threading
import time
import traceback
import zipfile
from pathlib import Path
from typing import Optional

from . import runtime as runtimes
from .config import Config, load_dotenv, ROOT
from .db import Store
from .manager import Manager, host_memory
from .tg import TgError, Telegram

STATUS_AR = {
    "running": "شغال ✅",
    "starting": "بيبدأ ⏳",
    "stopped": "واقف ⏹",
    "restarting": "بيرجع 🔄",
    "crashloop": "واقف بعد أعطال ⛔️",
}

WELCOME = """أهلاً 👋
ده مأوى، بوت استضافة البوتات بتاعك.

ابعتلي ملف بايثون (.py) أو مشروع مضغوط (.zip) وأنا:
• أشغله على طول
• أرجّعه لوحده لو وقع (بفاصل يزيد كل مرة)
• أوريك آخر سطور اللوج
• أبعتلك الغلط أول ما يقع
• أرجّع كل البوتات لو السيرفر نفسه قام

/help لكل الأوامر.
"""

HELP = """الأوامر:

/list — البوتات وحالتها
/logs <الاسم> [عدد السطور] — آخر اللوج (افتراضي 40)
/start <الاسم> — تشغيل
/stop <الاسم> — إيقاف
/restart <الاسم> — إعادة تشغيل
/delete <الاسم> — حذف البوت وملفاته
/host — حالة السيرفر والحدود
/allow — تسمح للجروب أو القناة اللي انت فيها
/deny <ايدي> — تشيل السماح
/runtimes — اللغات المتاحة على السيرفر
/whoami — ايديك وايدي الشات
/help — الرسالة دي

وترفع ملف .py أو .zip في أي وقت، من الخاص أو من جروب مسموح.
"""


def slugify(text: str) -> str:
    text = (text or "").strip().lower()
    text = re.sub(r"\.(py|zip)$", "", text)
    text = re.sub(r"[^a-z0-9_-]+", "-", text).strip("-_")
    return text[:32]


def human_uptime(seconds: int) -> str:
    seconds = max(0, int(seconds))
    if seconds < 60:
        return f"{seconds} ثانية"
    minutes, sec = divmod(seconds, 60)
    if minutes < 60:
        return f"{minutes} دقيقة"
    hours, minutes = divmod(minutes, 60)
    if hours < 24:
        return f"{hours} ساعة و{minutes} دقيقة"
    days, hours = divmod(hours, 24)
    return f"{days} يوم و{hours} ساعة"


class App:
    def __init__(self, cfg: Config, store: Store, tg: Telegram, manager: Manager) -> None:
        self.cfg = cfg
        self.store = store
        self.tg = tg
        self.manager = manager
        self._stop = threading.Event()
        self.started_at = time.time()

    # ---------- صاحب البوت ----------
    @property
    def owner_id(self) -> int:
        raw = self.store.kv_get("owner_id", "")
        if raw.strip().lstrip("-").isdigit():
            return int(raw)
        return int(self.cfg.owner_id)

    def owner_verified(self) -> bool:
        return self.store.kv_get("owner_verified", "0") == "1"

    def _write_owner_file(self, owner_id: int) -> None:
        try:
            (self.cfg.data_dir / "owner_id.txt").write_text(str(owner_id), encoding="utf-8")
        except OSError:
            pass

    def maybe_adopt_owner(self, msg: dict) -> None:
        """أول رسالة خاصة بتصلّح ايدي المالك لو كان تخمين، وتقفل البوت على اللي كلّم."""
        chat = msg.get("chat") or {}
        if chat.get("type") != "private" or self.owner_verified():
            return
        from_id = int((msg.get("from") or {}).get("id") or 0)
        if not from_id:
            return
        if from_id == self.owner_id:
            self.store.kv_set("owner_verified", "1")
            self._write_owner_file(from_id)
            return
        old = self.owner_id
        self.store.kv_set("owner_id", str(from_id))
        self.store.kv_set("owner_verified", "1")
        self._write_owner_file(from_id)
        print(f"[maawa] OWNER_ID_FIXED {old} -> {from_id}", flush=True)
        try:
            self.tg.send(
                from_id,
                f"اتقفلت على حسابك ✅\nايديك {from_id}، وده اللي هسمع منه من دلوقتي.",
            )
        except TgError:
            pass

    # ---------- صلاحيات ----------
    def allowed_chats(self) -> list[int]:
        return list(dict.fromkeys(self.store.allowed_chats() + self.cfg.extra_chats))

    def is_owner(self, user_id: Optional[int]) -> bool:
        try:
            return int(user_id or 0) == self.owner_id
        except (TypeError, ValueError):
            return False

    def authorized(self, msg: dict) -> bool:
        """الخاص: صاحبه بس. الجروب: لازم يكون مسموح + الأمر من صاحبه. القناة: مسموحة بس."""
        chat = msg.get("chat") or {}
        ctype = chat.get("type")
        chat_id = int(chat.get("id") or 0)
        if ctype == "private":
            return self.is_owner((msg.get("from") or {}).get("id"))
        if chat_id not in self.allowed_chats():
            return False
        if ctype == "channel":
            return True  # بوستات القناة بتيجي من الأدمنز بس
        return self.is_owner((msg.get("from") or {}).get("id"))

    # ---------- أدوات عرض ----------
    def bot_line(self, bot: dict) -> str:
        info = self.manager.info(bot)
        status = STATUS_AR.get(info["status"], info["status"])
        extra = ""
        if info["running"]:
            extra = f" — pid {info['pid']}، شغال من {human_uptime(info['uptime'])}، {info['rss_mb']:.0f} ميجا"
        elif bot.get("last_error"):
            extra = f" — آخر غلط: {bot['last_error'][:80]}"
        return f"• {bot['name']} ({bot['slug']}) — {status}{extra}"

    def bot_keyboard(self, bot: dict) -> dict:
        return {
            "inline_keyboard": [
                [
                    {"text": "▶️ تشغيل", "callback_data": f"r:{bot['id']}"},
                    {"text": "⏹ إيقاف", "callback_data": f"s:{bot['id']}"},
                    {"text": "🔄 إعادة", "callback_data": f"x:{bot['id']}"},
                ],
                [
                    {"text": "📜 اللوج", "callback_data": f"l:{bot['id']}"},
                    {"text": "🗑 حذف", "callback_data": f"d:{bot['id']}"},
                ],
            ]
        }

    def resolve(self, key: str) -> Optional[dict]:
        bot = self.store.find(key)
        if bot:
            return bot
        # لو الاسم فيه شرطة أو مسافات
        return None

    # ---------- التوجيه ----------
    def handle(self, update: dict) -> None:
        if "callback_query" in update:
            self.on_callback(update["callback_query"])
            return
        msg = update.get("message") or update.get("channel_post")
        if not msg:
            return
        if "message" in update:
            self.maybe_adopt_owner(msg)
        if "document" in msg:
            self.on_document(msg)
            return
        text = msg.get("text") or msg.get("caption") or ""
        if text.strip():
            self.on_text(msg, text)

    # ---------- رسايل نصية ----------
    def on_text(self, msg: dict, text: str) -> None:
        chat_id = int(msg["chat"]["id"])
        text = text.strip()
        head, _, rest = text.partition(" ")
        command = head.split("@")[0].lower().lstrip("/") if head.startswith("/") else ""
        args = rest.split()
        from_id = (msg.get("from") or {}).get("id")
        # /allow لازم يعدي حتى لو الشات لسه مش متسجل
        if not (self.authorized(msg) or (command == "allow" and self.is_owner(from_id))):
            self.refuse(msg)
            return
        if not text.startswith("/"):
            self.tg.send(chat_id, "ابعتلي ملف .py أو .zip وأنا أشغله، أو /help للأوامر.")
            return

        handlers = {
            "start": self.cmd_start,
            "help": self.cmd_help,
            "list": self.cmd_list,
            "status": self.cmd_list,
            "logs": self.cmd_logs,
            "stop": self.cmd_stop,
            "restart": self.cmd_restart,
            "delete": self.cmd_delete,
            "del": self.cmd_delete,
            "host": self.cmd_host,
            "allow": self.cmd_allow,
            "deny": self.cmd_deny,
            "ping": self.cmd_ping,
            "whoami": self.cmd_whoami,
            "runtimes": self.cmd_runtimes,
            "langs": self.cmd_runtimes,
        }
        handler = handlers.get(command)
        if handler is None:
            self.tg.send(chat_id, "مش فاهم الأمر ده. /help")
            return
        handler(msg, args)

    def refuse(self, msg: dict) -> None:
        chat = msg.get("chat") or {}
        ctype = chat.get("type")
        chat_id = int(chat.get("id") or 0)
        if ctype in {"group", "supergroup"}:
            if int(chat_id) not in self.allowed_chats():
                self.tg.send(
                    chat_id,
                    "الجروب ده مش متسجل عندي. صاحب البوت يكتب /allow هنا الأول.",
                    reply_to=msg.get("message_id"),
                )
            return
        if ctype == "channel":
            return
        # خاص: حد غريب
        self.tg.send(chat_id, "البوت ده خاص بصاحبه بس.")

    # ---------- أوامر ----------
    def cmd_start(self, msg: dict, args: list[str]) -> None:
        chat_id = int(msg["chat"]["id"])
        if not args:
            self.tg.send(chat_id, WELCOME)
            return
        bot = self.resolve(args[0])
        if not bot:
            self.tg.send(chat_id, f"مفيش بوت اسمه {args[0]}. /list")
            return
        self.store.update_bot(bot["id"], crash_count=0)
        ok, message = self.manager.start(self.store.bot(bot["id"]) or bot)
        fresh = self.store.bot(bot["id"]) or bot
        self.tg.send(
            chat_id,
            ("✅ " if ok else "❌ ") + message + "\n\n" + self.bot_line(fresh),
            reply_markup=self.bot_keyboard(fresh) if ok else None,
        )

    def cmd_help(self, msg: dict, args: list[str]) -> None:
        self.tg.send(int(msg["chat"]["id"]), HELP)

    def cmd_ping(self, msg: dict, args: list[str]) -> None:
        self.tg.send(
            int(msg["chat"]["id"]),
            f"أيوه شغال. السيرفر شغال من {human_uptime(int(time.time() - self.started_at))}.",
        )

    def cmd_whoami(self, msg: dict, args: list[str]) -> None:
        chat = msg.get("chat") or {}
        frm = msg.get("from") or {}
        self.tg.send(
            int(chat.get("id") or 0),
            f"ايديك: {frm.get('id')}\nايدي الشات: {chat.get('id')}\nنوع الشات: {chat.get('type')}",
        )

    def cmd_runtimes(self, msg: dict, args: list[str]) -> None:
        lines = ["اللغات على السيرفر ده:", ""]
        for name, (ok, version) in runtimes.probe_all().items():
            label = runtimes.LABELS.get(name, name)
            lines.append(f"{'✅' if ok else '❌'} {label} — {version}")
        self.tg.send(int(msg["chat"]["id"]), "\n".join(lines))

    def cmd_list(self, msg: dict, args: list[str]) -> None:
        chat_id = int(msg["chat"]["id"])
        bots = self.store.bots()
        if not bots:
            self.tg.send(chat_id, "مفيش بوتات لسه. ابعتلي ملف .py أو .zip.")
            return
        lines = [f"البوتات ({self.manager.alive_count()} شغال من {self.cfg.max_running} مسموح):", ""]
        for bot in bots:
            lines.append(self.bot_line(bot))
        text = "\n".join(lines)
        # أزرار لأول بوت لو واحد بس، عشان ما نزحمش
        markup = self.bot_keyboard(bots[0]) if len(bots) == 1 else None
        self.tg.send(chat_id, text, reply_markup=markup)

    def cmd_logs(self, msg: dict, args: list[str]) -> None:
        chat_id = int(msg["chat"]["id"])
        if not args:
            self.tg.send(chat_id, "اكتب: /logs <اسم البوت> [عدد السطور]")
            return
        bot = self.resolve(args[0])
        if not bot:
            self.tg.send(chat_id, f"مفيش بوت اسمه {args[0]}. /list")
            return
        lines = 40
        if len(args) > 1 and args[1].isdigit():
            lines = max(5, min(200, int(args[1])))
        tail = self.manager.tail(bot, lines)
        self.tg.send(chat_id, f"📜 آخر {lines} سطر من لوج {bot['name']}:\n\n{tail}")

    def cmd_stop(self, msg: dict, args: list[str]) -> None:
        chat_id = int(msg["chat"]["id"])
        if not args:
            self.tg.send(chat_id, "اكتب: /stop <اسم البوت>")
            return
        bot = self.resolve(args[0])
        if not bot:
            self.tg.send(chat_id, f"مفيش بوت اسمه {args[0]}. /list")
            return
        ok, message = self.manager.stop(bot)
        self.tg.send(chat_id, ("✅ " if ok else "❌ ") + message)

    def cmd_restart(self, msg: dict, args: list[str]) -> None:
        chat_id = int(msg["chat"]["id"])
        if not args:
            self.tg.send(chat_id, "اكتب: /restart <اسم البوت>")
            return
        bot = self.resolve(args[0])
        if not bot:
            self.tg.send(chat_id, f"مفيش بوت اسمه {args[0]}. /list")
            return
        ok, message = self.manager.restart(bot)
        fresh = self.store.bot(bot["id"]) or bot
        self.tg.send(chat_id, ("✅ " if ok else "❌ ") + message, reply_markup=self.bot_keyboard(fresh))

    def cmd_delete(self, msg: dict, args: list[str]) -> None:
        chat_id = int(msg["chat"]["id"])
        if not args:
            self.tg.send(chat_id, "اكتب: /delete <اسم البوت>")
            return
        bot = self.resolve(args[0])
        if not bot:
            self.tg.send(chat_id, f"مفيش بوت اسمه {args[0]}. /list")
            return
        ok, message = self.manager.delete(bot)
        self.tg.send(chat_id, ("✅ " if ok else "❌ ") + message)

    def cmd_host(self, msg: dict, args: list[str]) -> None:
        chat_id = int(msg["chat"]["id"])
        usage = shutil.disk_usage(str(self.cfg.data_dir))
        free_gb = usage.free / (1024 ** 3)
        try:
            load = os.getloadavg()
            load_text = f"{load[0]:.2f} / {load[1]:.2f} / {load[2]:.2f}"
        except OSError:
            load_text = "مش متاح"
        bots = self.store.bots()
        text = (
            "🖥 حالة السيرفر\n\n"
            f"مأوى شغال من: {human_uptime(int(time.time() - self.started_at))}\n"
            f"البوتات: {self.manager.alive_count()} شغال / {len(bots)} محفوظ "
            f"(الحد {self.cfg.max_running} شغال، {self.cfg.max_bots} محفوظ)\n"
            f"حد الذاكرة للبوت: {self.cfg.mem_limit_mb} ميجا\n"
            f"مساحة فاضية: {free_gb:.1f} جيجا\n"
            f"ذاكرة فاضية: {host_memory()[0]} ميجا من {host_memory()[1]}\n"
            f"الحمل: {load_text}\n"
            f"بايثون: {platform.python_version()} على {platform.system()}"
        )
        self.tg.send(chat_id, text)

    def cmd_allow(self, msg: dict, args: list[str]) -> None:
        chat = msg.get("chat") or {}
        chat_id = int(chat.get("id") or 0)
        if chat.get("type") in {"group", "supergroup"}:
            added = self.store.allow_chat(chat_id)
            self.tg.send(
                chat_id,
                "تمام، الجروب ده بقى مسموح ✅\nابعت /list أو ارفع ملف .py هنا."
                if added
                else "الجروب ده مسموح أصلاً ✅",
            )
            return
        if args and args[0].lstrip("-").isdigit():
            target = int(args[0])
            added = self.store.allow_chat(target)
            self.tg.send(chat_id, f"تمام، {target} بقى مسموح ✅" if added else f"{target} مسموح أصلاً.")
            return
        forwarded = msg.get("forward_from_chat") or msg.get("forward_origin", {}).get("chat")
        if forwarded:
            target = int(forwarded["id"])
            title = forwarded.get("title") or forwarded.get("username") or str(target)
            added = self.store.allow_chat(target)
            self.tg.send(
                chat_id,
                f"تمام، «{title}» ({target}) بقى مسموح ✅" if added else f"«{title}» مسموح أصلاً.",
            )
            return
        current = self.allowed_chats()
        listing = "\n".join(f"• {c}" for c in current) or "(مفيش)"
        self.tg.send(
            chat_id,
            "عشان تسمح بجروب: اكتب /allow جوه الجروب.\n"
            "عشان تسمح بقناة: حوّل بوست منها هنا واكتب /allow، أو /allow <ايدي القناة>.\n\n"
            f"المسموح دلوقتي:\n{listing}",
        )

    def cmd_deny(self, msg: dict, args: list[str]) -> None:
        chat_id = int(msg["chat"]["id"])
        if not args or not args[0].lstrip("-").isdigit():
            self.tg.send(chat_id, "اكتب: /deny <ايدي الجروب أو القناة>")
            return
        removed = self.store.disallow_chat(int(args[0]))
        self.tg.send(chat_id, "شلته ✅" if removed else "ده مش مسموح أصلاً.")

    # ---------- رفع الملفات ----------
    def on_document(self, msg: dict) -> None:
        chat = msg.get("chat") or {}
        chat_id = int(chat.get("id") or 0)
        if not self.authorized(msg):
            self.refuse(msg)
            return

        doc = msg["document"]
        file_name = str(doc.get("file_name") or "bot.py")
        size = int(doc.get("file_size") or 0)
        if size > self.cfg.max_upload_bytes:
            self.tg.send(
                chat_id,
                f"الملف كبير: {size // (1024*1024)} ميجا والحد {self.cfg.max_upload_mb} ميجا.",
            )
            return
        if self.store.count() >= self.cfg.max_bots:
            self.tg.send(chat_id, f"وصلت لحد {self.cfg.max_bots} بوت محفوظ. امسح واحد الأول.")
            return
        lower = file_name.lower()
        allowed = (
            ".py", ".zip", ".js", ".mjs", ".cjs", ".php", ".rb", ".go",
            ".java", ".jar", ".sh", ".json", ".txt", ".env", ".cfg", ".ini", ".toml",
        )
        if not any(lower.endswith(ext) for ext in allowed):
            self.tg.send(chat_id, "امتداد الملف ده مش مدعوم. ابعت .py .js .php .rb .go .java .jar .sh أو .zip.")
            return

        caption = (msg.get("caption") or "").strip()
        base = caption or Path(file_name).stem
        slug = slugify(base) or "bot"
        existing = self.store.find(slug)

        bot_dir = self.cfg.bots_dir / slug
        staging = self.cfg.tmp_dir / f"upload-{int(time.time()*1000)}"
        staging.mkdir(parents=True, exist_ok=True)
        try:
            info = self.tg.get_file(str(doc["file_id"]))
            remote = str(info.get("file_path") or "")
            if not remote:
                raise TgError("getFile", 0, "مفيش مسار للملف")
            local = self.tg.download(remote, staging / file_name)
        except (TgError, OSError) as exc:
            self.tg.send(chat_id, f"مش قادر أنزّل الملف: {exc}")
            shutil.rmtree(staging, ignore_errors=True)
            return

        try:
            if lower.endswith(".zip"):
                self._extract_zip(local, bot_dir)
            else:
                bot_dir.mkdir(parents=True, exist_ok=True)
                shutil.copy2(local, bot_dir / file_name)
        except (zipfile.BadZipFile, ValueError, OSError) as exc:
            self.tg.send(chat_id, f"الملف مش سليم: {exc}")
            shutil.rmtree(staging, ignore_errors=True)
            return
        finally:
            shutil.rmtree(staging, ignore_errors=True)

        runtime_name, entry = runtimes.detect(bot_dir)
        if not entry or not runtime_name:
            self.tg.send(
                chat_id,
                "استلمت الملفات بس مش لاقي ملف التشغيل.\n"
                "سمّي الملف الرئيسي main.py / index.js / index.php / main.go / main.rb / Main.java / run.sh،\n"
                "أو حط maawa.json فيه {\"entry\": \"اسم_الملف\", \"runtime\": \"python\"}.",
            )
            return
        lang = runtimes.LABELS.get(runtime_name, runtime_name)
        available, version = runtimes.probe(runtime_name)
        if not available:
            self.tg.send(
                chat_id,
                f"المشروع ده {lang}، و{lang} مش متسطب على السيرفر ({version}).\n"
                "شغّل install.sh على السيرفر أو ثبّته وبعدين ابعت الملف تاني.\n"
                "/runtimes بيوريك المتاح.",
            )
            return

        if existing:
            self.store.update_bot(
                existing["id"], entry=entry, runtime=runtime_name, name=existing["name"]
            )
            bot = self.store.bot(existing["id"]) or existing
            ok, message = self.manager.restart(bot)
            fresh = self.store.bot(bot["id"]) or bot
            self.tg.send(
                chat_id,
                f"حدّثت ملفات {bot['name']} ({entry} — {lang}) وأعدت تشغيله.\n"
                + ("✅ " if ok else "❌ ")
                + message,
                reply_markup=self.bot_keyboard(fresh),
            )
            return

        bot_id = self.store.add_bot(slug, base, entry, runtime_name, chat_id)
        bot = self.store.bot(bot_id)
        ok, message = self.manager.start(bot)
        fresh = self.store.bot(bot_id) or bot
        head = (
            f"استلمت {file_name} وعملت بوت اسمه «{fresh['name']}».\n"
            f"اللغة: {lang} — ملف التشغيل: {entry}\n"
        )
        if ok:
            self.tg.send(
                chat_id,
                head + "شغلته ✅ — /logs " + slug + " لو عايز تشوف أول سطور.",
                reply_markup=self.bot_keyboard(fresh),
            )
        else:
            self.tg.send(chat_id, head + "بس مش قدر يشغله: " + message, reply_markup=self.bot_keyboard(fresh))

    def _extract_zip(self, archive: Path, dest: Path) -> None:
        dest.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(archive) as zf:
            names = [n for n in zf.namelist() if not n.endswith("/")]
            if len(names) > 500:
                raise ValueError("أكتر من 500 ملف في المشروع")
            total = sum(zf.getinfo(n).file_size for n in names)
            if total > 60 * 1024 * 1024:
                raise ValueError("المشروع أكبر من 60 ميجا بعد فك الضغط")
            for name in names:
                if name.startswith("__MACOSX/") or name.endswith(".DS_Store"):
                    continue
                clean = os.path.normpath(name)
                if clean.startswith("..") or os.path.isabs(clean):
                    raise ValueError("مسار غريب جوه الملف المضغوط")
                target = dest / clean
                target.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(name) as src, open(target, "wb") as out:
                    shutil.copyfileobj(src, out)
        # لو كله جوه فولدر واحد، طلّعه لفوق
        children = [p for p in dest.iterdir() if p.name not in {"__MACOSX"}]
        if len(children) == 1 and children[0].is_dir():
            inner = children[0]
            for item in list(inner.iterdir()):
                shutil.move(str(item), str(dest / item.name))
            inner.rmdir()

    # ---------- الأزرار ----------
    def on_callback(self, cq: dict) -> None:
        data = str(cq.get("data") or "")
        msg = cq.get("message") or {}
        chat_id = int((msg.get("chat") or {}).get("id") or 0)
        user_id = (cq.get("from") or {}).get("id")
        if not self.is_owner(user_id):
            self.tg.answer_callback(str(cq.get("id")), "مش مسموح")
            return
        if ":" not in data:
            self.tg.answer_callback(str(cq.get("id")))
            return
        action, _, raw_id = data.partition(":")
        bot = self.store.bot(int(raw_id)) if raw_id.isdigit() else None
        if not bot:
            self.tg.answer_callback(str(cq.get("id")), "البوت ده مش موجود")
            return
        self.tg.answer_callback(str(cq.get("id")))

        if action == "r":
            self.store.update_bot(bot["id"], crash_count=0)
            ok, message = self.manager.start(self.store.bot(bot["id"]) or bot)
        elif action == "s":
            ok, message = self.manager.stop(bot)
        elif action == "x":
            ok, message = self.manager.restart(bot)
        elif action == "l":
            ok, message = True, f"📜 {bot['name']}:\n\n{self.manager.tail(bot, 40)}"
        elif action == "d":
            ok, message = self.manager.delete(bot)
        else:
            return
        fresh = self.store.bot(bot["id"])
        if fresh:
            message = message + "\n\n" + self.bot_line(fresh)
        try:
            if msg.get("message_id"):
                self.tg.edit(chat_id, int(msg["message_id"]), message, self.bot_keyboard(fresh) if fresh else None)
            else:
                self.tg.send(chat_id, message)
        except TgError:
            self.tg.send(chat_id, message)

    # ---------- بذور من الريبو ----------
    # ملفات البوت اللي بنسيبها في مكانها جوه مجلد البوت (حالة، لوج، شغل مؤقت)
    KEEP_IN_BOT_DIR = {"state.json", "logs", "work", "tmp", ".venv"}

    def seed_from_repo(self) -> tuple[list[str], list[str]]:
        """يقرا مجلد bots/ في الريبو، ينسخ كود كل بوت لمكانه، ويسجّله محفوظ وشغال."""
        seeded: list[str] = []
        failed: list[str] = []
        repo_bots = self.cfg.root / "bots"
        if not repo_bots.is_dir():
            return seeded, failed
        for src in sorted(repo_bots.iterdir()):
            if not src.is_dir() or src.name.startswith("."):
                continue
            try:
                runtime_name, entry = runtimes.detect(src)
                if not entry or not runtime_name:
                    failed.append(f"{src.name}: مفيش ملف تشغيل معروف جوه bots/{src.name}")
                    continue
                slug = slugify(src.name) or src.name.lower()
                self._sync_bot_dir(src, self.cfg.bots_dir / slug)
                bot = self.store.find(slug)
                if bot is None:
                    bot_id = self.store.add_bot(slug, src.name, entry, runtime_name, self.cfg.owner_id)
                else:
                    bot_id = int(bot["id"])
                    self.store.update_bot(bot_id, entry=entry, runtime=runtime_name)
                self.store.update_bot(bot_id, desired="running", crash_count=0, last_error=None)
                seeded.append(slug)
            except Exception as exc:  # noqa: BLE001 — بوت واحد مايوقّعش الباقي
                failed.append(f"{src.name}: {exc}")
        return seeded, failed

    def _sync_bot_dir(self, src: Path, dest: Path) -> None:
        """ينسخ كود البوت من الريبو لمجلده، ويسيب حالته القديمة زي ما هي."""
        dest.mkdir(parents=True, exist_ok=True)
        for item in src.iterdir():
            if item.name in self.KEEP_IN_BOT_DIR:
                continue
            target = dest / item.name
            if item.is_dir():
                shutil.copytree(item, target, dirs_exist_ok=True)
            else:
                shutil.copy2(item, target)

    # ---------- الحلقة الرئيسية ----------
    def request_stop(self, *_args) -> None:
        self._stop.set()

    def run(self) -> int:
        seeded, failed = self.seed_from_repo()
        if seeded:
            print(f"[maawa] بذور من الريبو: {', '.join(seeded)}", flush=True)
        if failed:
            print(f"[maawa] بذور فشلت: {failed}", flush=True)
        self.manager.start_all()
        self.manager.start_supervisor()
        try:
            me = self.tg.call("getMe")
            self.tg.username = str(me.get("username") or "")
        except TgError as exc:
            print(f"[maawa] getMe فشل: {exc}", file=sys.stderr)
        self.tg.set_commands()

        count = self.manager.alive_count()
        note = f"✅ مأوى اشتغل.\nبوتات شغالة: {count} من {self.cfg.max_running}.\n/host للتفاصيل."
        if seeded:
            note += "\n\nمن مجلد bots/: " + "، ".join(seeded)
        if failed:
            note += "\n\n⚠️ بوتات ما قامتش:\n" + "\n".join(f"• {f}" for f in failed)
        try:
            self.tg.send(self.owner_id, note)
        except TgError as exc:
            print(f"[maawa] مش قادر أبعت رسالة البدء: {exc}", file=sys.stderr)

        offset = int(self.store.kv_get("update_offset", "0") or 0)
        print(f"[maawa] polling — owner {self.cfg.owner_id}, @{self.tg.username or '?'}", flush=True)
        while not self._stop.is_set():
            try:
                updates = self.tg.get_updates(offset, self.cfg.poll_timeout)
            except TgError as exc:
                if exc.code == 409:
                    time.sleep(3)
                    continue
                print(f"[maawa] poll: {exc}", file=sys.stderr)
                time.sleep(2)
                continue
            except Exception as exc:  # noqa: BLE001
                print(f"[maawa] poll: {exc}", file=sys.stderr)
                time.sleep(2)
                continue
            if not updates:
                time.sleep(0.2)
                continue
            for update in updates:
                offset = max(offset, int(update.get("update_id") or 0) + 1)
                self.store.kv_set("update_offset", str(offset))
                try:
                    self.handle(update)
                except Exception:  # noqa: BLE001 — أمر واحد مايوقّعش البوت
                    traceback.print_exc()
        return 0


def main() -> int:
    load_dotenv(ROOT / ".env")
    cfg = Config()
    if not cfg.token or not cfg.owner_id:
        print(
            "لازم MAAWA_TG_TOKEN و MAAWA_OWNER_ID — حطهم في .env جنب المشروع أو في البيئة.",
            file=sys.stderr,
        )
        return 2
    cfg.prepare()
    from .health import ffmpeg_version, start as start_health

    print(f"ffmpeg: {ffmpeg_version()}", flush=True)
    start_health(cfg.db_path)
    store = Store(cfg.db_path)
    tg = Telegram(cfg.token, cfg.tg_base)
    manager = Manager(cfg, store, notify=lambda text: None)
    app = App(cfg, store, tg, manager)
    manager.notify = lambda text: tg.send(app.owner_id, text)
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            signal.signal(sig, app.request_stop)
        except (ValueError, OSError):
            pass
    try:
        return app.run()
    finally:
        manager.shutdown()


if __name__ == "__main__":
    raise SystemExit(main())
