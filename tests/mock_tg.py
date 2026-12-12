"""سيرفر Telegram وهمي للاختبار — نفس واجهة الـ Bot API اللي بنستخدمها."""
from __future__ import annotations

import http.server
import json
import threading
import time
import urllib.parse


class MockTelegram:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.updates: list[dict] = []
        self.calls: list[dict] = []
        self.files: dict[str, bytes] = {}
        self.file_ids: dict[str, str] = {}
        self._update_id = 1
        self._msg_id = 500
        self._file_seq = 1
        handler = self._handler()
        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.httpd.daemon_threads = True
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    # ---------- HTTP ----------
    def _handler(self):
        mock = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *_args):  # هادي
                return

            def _send_json(self, obj, code=200):
                body = json.dumps(obj).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):  # تحميل ملفات
                if not self.path.startswith("/file/"):
                    self.send_error(404)
                    return
                parts = self.path.split("/", 3)
                remote = urllib.parse.unquote(parts[3]) if len(parts) > 3 else ""
                data = mock.files.get(remote)
                if data is None:
                    self.send_error(404)
                    return
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) if length else b"{}"
                try:
                    params = json.loads(raw or b"{}")
                except ValueError:
                    params = {}
                parts = self.path.strip("/").split("/")
                method = parts[1] if len(parts) > 1 else ""
                result = mock.handle(method, params)
                if isinstance(result, tuple):
                    payload, code = result
                    self._send_json(payload, code)
                else:
                    self._send_json({"ok": True, "result": result})

        return Handler

    @property
    def base(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def stop(self) -> None:
        self.httpd.shutdown()

    # ---------- منطق الـ API ----------
    def handle(self, method: str, params: dict):
        with self.lock:
            self.calls.append({"method": method, "params": params, "at": time.time()})
            if method == "getMe":
                return {"id": 777000, "is_bot": True, "first_name": "Maawa", "username": "maawa_test_bot"}
            if method == "getUpdates":
                offset = int(params.get("offset") or 0)
                ready = [u for u in self.updates if int(u["update_id"]) >= offset]
                if not ready:
                    time.sleep(0.1)
                return ready
            if method == "sendMessage":
                self._msg_id += 1
                return {
                    "message_id": self._msg_id,
                    "date": int(time.time()),
                    "chat": {"id": params.get("chat_id"), "type": "private"},
                    "text": params.get("text", ""),
                }
            if method == "getFile":
                remote = self.file_ids.get(str(params.get("file_id")))
                if not remote:
                    return ({"ok": False, "error_code": 400, "description": "file not found"}, 400)
                return {"file_id": params.get("file_id"), "file_path": remote, "file_size": len(self.files[remote])}
            if method in {"setMyCommands", "answerCallbackQuery", "editMessageText", "deleteMessage"}:
                return True
            return True

    # ---------- ضخ تحديثات ----------
    def _push(self, update: dict) -> None:
        with self.lock:
            update["update_id"] = self._update_id
            self._update_id += 1
            self.updates.append(update)

    def push_text(
        self,
        text: str,
        user_id: int = 42,
        chat_id: int | None = None,
        chat_type: str = "private",
        title: str = "",
    ) -> None:
        self._msg_id += 1
        chat = {"id": chat_id if chat_id is not None else user_id, "type": chat_type}
        if title:
            chat["title"] = title
        self._push(
            {
                "message": {
                    "message_id": self._msg_id,
                    "from": {"id": user_id, "is_bot": False, "first_name": "Hassan"},
                    "chat": chat,
                    "date": int(time.time()),
                    "text": text,
                }
            }
        )

    def push_channel_post(self, text: str, chat_id: int = -1001234567890, title: str = "قناتي") -> None:
        self._msg_id += 1
        self._push(
            {
                "channel_post": {
                    "message_id": self._msg_id,
                    "chat": {"id": chat_id, "type": "channel", "title": title},
                    "date": int(time.time()),
                    "text": text,
                }
            }
        )

    def push_document(
        self,
        filename: str,
        content: bytes,
        user_id: int = 42,
        caption: str | None = None,
        chat_id: int | None = None,
        chat_type: str = "private",
    ) -> None:
        with self.lock:
            self._file_seq += 1
            remote = f"documents/{self._file_seq}/{filename}"
            file_id = f"file-{self._file_seq}"
            self.files[remote] = content
            self.file_ids[file_id] = remote
        self._msg_id += 1
        msg = {
            "message_id": self._msg_id,
            "from": {"id": user_id, "is_bot": False, "first_name": "Hassan"},
            "chat": {"id": chat_id if chat_id is not None else user_id, "type": chat_type},
            "date": int(time.time()),
            "document": {
                "file_id": file_id,
                "file_name": filename,
                "file_size": len(content),
                "mime_type": "application/octet-stream",
            },
        }
        if caption:
            msg["caption"] = caption
        self._push({"message": msg})

    def push_callback(self, data: str, user_id: int = 42, chat_id: int = 42, message_id: int = 501) -> None:
        self._push(
            {
                "callback_query": {
                    "id": f"cb-{self._update_id}",
                    "from": {"id": user_id, "is_bot": False, "first_name": "Hassan"},
                    "data": data,
                    "message": {
                        "message_id": message_id,
                        "chat": {"id": chat_id, "type": "private"},
                        "date": int(time.time()),
                    },
                }
            }
        )

    # ---------- قراءة اللي حصل ----------
    def sends(self, chat_id: int | None = None) -> list[str]:
        with self.lock:
            out = []
            for call in self.calls:
                if call["method"] != "sendMessage":
                    continue
                if chat_id is not None and int(call["params"].get("chat_id") or 0) != int(chat_id):
                    continue
                out.append(str(call["params"].get("text") or ""))
            return out

    def edits(self) -> list[str]:
        with self.lock:
            return [str(c["params"].get("text") or "") for c in self.calls if c["method"] == "editMessageText"]

    def wait_text(self, needle: str, timeout: float = 20.0, chat_id: int | None = None, start: int = 0) -> str:
        deadline = time.time() + timeout
        while time.time() < deadline:
            for text in self.sends(chat_id)[start:]:
                if needle in text:
                    return text
            time.sleep(0.1)
        return ""

    def wait_any(self, needles: list[str], timeout: float = 20.0, start: int = 0) -> str:
        deadline = time.time() + timeout
        while time.time() < deadline:
            for text in self.sends()[start:]:
                if any(n in text for n in needles):
                    return text
            time.sleep(0.1)
        return ""
