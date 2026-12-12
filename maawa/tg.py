"""عميل Telegram صغير على stdlib بس — مفيش pip ولا مكتبات خارجية."""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Optional

MAX_TEXT = 4000


class TgError(Exception):
    def __init__(self, method: str, code: int, description: str) -> None:
        super().__init__(f"{method} فشل ({code}): {description}")
        self.method = method
        self.code = code
        self.description = description


class Telegram:
    def __init__(self, token: str, base: str = "https://api.telegram.org", timeout: int = 45) -> None:
        self.token = token
        self.base = base.rstrip("/")
        self.timeout = timeout
        self.username: Optional[str] = None

    # ---------- الأساس ----------
    def call(self, method: str, _http_timeout: Optional[int] = None, **params: Any) -> Any:
        url = f"{self.base}/bot{self.token}/{method}"
        data = json.dumps(params).encode("utf-8")
        req = urllib.request.Request(
            url, data=data, headers={"Content-Type": "application/json"}
        )
        try:
            with urllib.request.urlopen(req, timeout=_http_timeout or self.timeout) as resp:
                payload = json.loads(resp.read().decode("utf-8", "replace"))
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", "replace")
            try:
                payload = json.loads(body)
            except ValueError:
                raise TgError(method, exc.code, body[:200]) from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise TgError(method, 0, f"شبكة: {exc}") from exc

        if not payload.get("ok"):
            raise TgError(method, int(payload.get("error_code") or 0), str(payload.get("description") or "?"))
        return payload.get("result")

    # ---------- رسايل ----------
    @staticmethod
    def chunks(text: str, limit: int = MAX_TEXT) -> list[str]:
        text = text or ""
        if len(text) <= limit:
            return [text]
        out: list[str] = []
        rest = text
        while rest:
            if len(rest) <= limit:
                out.append(rest)
                break
            cut = rest.rfind("\n", 0, limit)
            if cut < limit // 2:
                cut = limit
            out.append(rest[:cut])
            rest = rest[cut:].lstrip("\n")
        return out

    def send(
        self,
        chat_id: int,
        text: str,
        reply_markup: Optional[dict] = None,
        reply_to: Optional[int] = None,
        silent: bool = False,
    ) -> list[dict]:
        results: list[dict] = []
        parts = self.chunks(text)
        for index, part in enumerate(parts):
            params: dict[str, Any] = {
                "chat_id": chat_id,
                "text": part,
                "disable_web_page_preview": True,
            }
            if silent:
                params["disable_notification"] = True
            if index == len(parts) - 1 and reply_markup:
                params["reply_markup"] = reply_markup
            if index == 0 and reply_to:
                params["reply_to_message_id"] = reply_to
            try:
                results.append(self.call("sendMessage", **params))
            except TgError as exc:
                # لو الرد على رسالة قديمة اتشالت، ابعت من غير رد
                if exc.code == 400 and "reply" in exc.description.lower():
                    params.pop("reply_to_message_id", None)
                    results.append(self.call("sendMessage", **params))
                else:
                    raise
        return results

    def edit(self, chat_id: int, message_id: int, text: str, reply_markup: Optional[dict] = None) -> None:
        params: dict[str, Any] = {
            "chat_id": chat_id,
            "message_id": message_id,
            "text": text[:MAX_TEXT],
            "disable_web_page_preview": True,
        }
        if reply_markup:
            params["reply_markup"] = reply_markup
        try:
            self.call("editMessageText", **params)
        except TgError as exc:
            if "not modified" in exc.description.lower():
                return
            raise

    def answer_callback(self, callback_id: str, text: str = "") -> None:
        try:
            self.call("answerCallbackQuery", callback_query_id=callback_id, text=text[:200])
        except TgError:
            pass

    # ---------- polling وملفات ----------
    def get_updates(self, offset: int, timeout: int) -> list[dict]:
        result = self.call(
            "getUpdates",
            _http_timeout=timeout + 15,
            offset=offset,
            timeout=timeout,
            allowed_updates=["message", "channel_post", "callback_query"],
        )
        return list(result or [])

    def get_file(self, file_id: str) -> dict:
        return self.call("getFile", file_id=file_id)

    def download(self, file_path: str, dest: Path) -> Path:
        url = f"{self.base}/file/bot{self.token}/{file_path}"
        dest = Path(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        with urllib.request.urlopen(url, timeout=60) as resp, open(dest, "wb") as fh:
            while True:
                block = resp.read(64 * 1024)
                if not block:
                    break
                fh.write(block)
                if fh.tell() > 64 * 1024 * 1024:
                    raise TgError("download", 0, "الملف كبير أوي")
        return dest

    def set_commands(self) -> None:
        commands = [
            {"command": "list", "description": "البوتات وحالتها"},
            {"command": "logs", "description": "آخر سطور لوج بوت"},
            {"command": "start", "description": "تشغيل بوت"},
            {"command": "stop", "description": "إيقاف بوت"},
            {"command": "restart", "description": "إعادة تشغيل بوت"},
            {"command": "delete", "description": "حذف بوت"},
            {"command": "host", "description": "حالة السيرفر"},
            {"command": "runtimes", "description": "اللغات المتاحة على السيرفر"},
            {"command": "allow", "description": "تسمح بجروب أو قناة"},
            {"command": "help", "description": "المساعدة"},
        ]
        try:
            self.call("setMyCommands", commands=commands)
        except TgError:
            pass
