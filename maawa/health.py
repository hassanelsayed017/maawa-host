"""نقطة صحة صغيرة — سيرفر HTTP على stdlib يقول إن المشرف شغال، ومنه نسخة ffmpeg."""
from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

START = time.time()
_cache: dict[str, str] = {}


def ffmpeg_version() -> str:
    """أول سطر من ffmpeg -version، أو رسالة بتقول إنه مش موجود."""
    if "v" in _cache:
        return _cache["v"]
    try:
        res = subprocess.run(["ffmpeg", "-version"], capture_output=True, text=True, timeout=15)
        first = ""
        if res.stdout:
            first = res.stdout.splitlines()[0].strip() if res.stdout.strip() else ""
        out = first or f"exit {res.returncode}"
    except Exception as exc:  # noqa: BLE001
        out = f"missing ({exc})"
    _cache["v"] = out
    return out


def bot_counts(db_path: str) -> dict:
    """عدد البوتات في القاعدة حسب الحالة زي ما هي متخزنة."""
    out = {"total": 0, "by_status": {}}
    try:
        con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=3)
        try:
            rows = con.execute("SELECT status, COUNT(*) FROM bots GROUP BY status").fetchall()
        finally:
            con.close()
    except Exception:  # noqa: BLE001
        out["error"] = True
        return out
    for status, n in rows:
        out["by_status"][str(status)] = int(n)
        out["total"] += int(n)
    return out


class _Handler(BaseHTTPRequestHandler):
    db_path = ""

    def do_GET(self):  # noqa: N802
        payload = {
            "status": "ok",
            "service": "maawa",
            "uptime_s": int(time.time() - START),
            "ffmpeg": ffmpeg_version(),
            "bots": bot_counts(self.db_path),
        }
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except OSError:
            pass

    def log_message(self, *args):  # noqa: D102
        return


def start(db_path: str, port: int | None = None) -> ThreadingHTTPServer | None:
    """يشغّل السيرفر في ثريد خلفي. لو المنفذ مشغول يطبع ويكمل من غير سيرفر."""
    if port is None:
        try:
            port = int(os.environ.get("PORT", "8080"))
        except ValueError:
            port = 8080
    _Handler.db_path = db_path
    try:
        srv = ThreadingHTTPServer(("0.0.0.0", port), _Handler)
    except OSError as exc:
        print(f"health: تعذر فتح المنفذ {port}: {exc}", flush=True)
        return None
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    print(f"health: بيسمع على 0.0.0.0:{port}", flush=True)
    return srv
