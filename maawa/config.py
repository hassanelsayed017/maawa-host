"""إعدادات مأوى — كل حاجة من متغيرات البيئة أو ملف .env جنب المشروع."""
from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def load_dotenv(path: Path) -> None:
    """يقرا .env بسيط (KEY=VALUE) ويحط القيم اللي مش موجودة في البيئة."""
    if not path.exists():
        return
    try:
        raw_lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return
    for raw in raw_lines:
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


def _int(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return int(float(raw))
    except ValueError:
        return default


def _list_int(name: str) -> list[int]:
    raw = os.environ.get(name, "").strip()
    out: list[int] = []
    for part in raw.split(","):
        part = part.strip()
        if not part:
            continue
        try:
            out.append(int(part))
        except ValueError:
            continue
    return out


def _backoff() -> list[int]:
    raw = os.environ.get("MAAWA_BACKOFF", "10,30,60,120,300")
    out: list[int] = []
    for part in raw.split(","):
        part = part.strip()
        if not part:
            continue
        try:
            out.append(max(1, int(float(part))))
        except ValueError:
            continue
    return out or [10, 30, 60, 120, 300]


class Config:
    """كل الحدود والمسارات في مكان واحد."""

    def __init__(self) -> None:
        self.root = ROOT
        data = os.environ.get("MAAWA_DATA", "").strip()
        self.data_dir = Path(data) if data else ROOT / "data"
        self.bots_dir = self.data_dir / "bots"
        self.tmp_dir = self.data_dir / "tmp"
        self.db_path = self.data_dir / "maawa.db"

        self.token = os.environ.get("MAAWA_TG_TOKEN", "").strip()
        self.owner_id = _int("MAAWA_OWNER_ID", 0)
        self.tg_base = os.environ.get("MAAWA_TG_BASE", "https://api.telegram.org").rstrip("/")

        # حدود الموارد
        self.max_running = _int("MAAWA_MAX_RUNNING", 4)
        self.max_bots = _int("MAAWA_MAX_BOTS", 20)
        self.mem_limit_mb = _int("MAAWA_MEM_LIMIT_MB", 384)
        self.file_size_limit_mb = _int("MAAWA_FILE_LIMIT_MB", 64)
        self.log_max_bytes = _int("MAAWA_LOG_MAX_BYTES", 5 * 1024 * 1024)
        self.max_upload_mb = _int("MAAWA_MAX_UPLOAD_MB", 15)
        self.max_upload_bytes = self.max_upload_mb * 1024 * 1024

        # الإشراف
        self.backoff = _backoff()
        self.stable_seconds = _int("MAAWA_STABLE_SECONDS", 300)
        self.tick_seconds = float(_int("MAAWA_TICK_SECONDS", 1))
        self.install_deps = _int("MAAWA_INSTALL_DEPS", 1) == 1
        self.build_timeout = _int("MAAWA_BUILD_TIMEOUT", 300)
        self.poll_timeout = _int("MAAWA_POLL_TIMEOUT", 25)

        # شاتات إضافية مسموحة (جروبات/قنوات) غير اللي تتضاف من البوت
        self.extra_chats = _list_int("MAAWA_EXTRA_CHATS")

    @property
    def max_crash_attempts(self) -> int:
        return len(self.backoff)

    def prepare(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.bots_dir.mkdir(parents=True, exist_ok=True)
        self.tmp_dir.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(self.data_dir, 0o700)
        except OSError:
            pass
