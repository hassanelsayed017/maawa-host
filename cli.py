#!/usr/bin/env python3
"""أدوات سطر أوامر لمأوى — تنشر بوت من على السيرفر نفسه (بدون تيليجرام).

    python3 cli.py deploy <مسار المشروع> <اسم>   # ينشر بوت (نسخ الملفات + تسجيله)
    python3 cli.py list                          # البوتات
    python3 cli.py logs <اسم> [عدد]
"""
from __future__ import annotations

import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from maawa import runtime as runtimes  # noqa: E402
from maawa.config import Config, load_dotenv, ROOT  # noqa: E402
from maawa.db import Store  # noqa: E402


def main(argv: list[str]) -> int:
    load_dotenv(ROOT / ".env")
    cfg = Config()
    cfg.prepare()
    store = Store(cfg.db_path)
    if not argv:
        print(__doc__)
        return 2
    cmd = argv[0]
    if cmd == "deploy" and len(argv) >= 3:
        source = Path(argv[1]).resolve()
        name = argv[2]
        slug = "".join(c if c.isalnum() or c in "-_" else "-" for c in name.lower())[:32] or "bot"
        dest = cfg.bots_dir / slug
        if dest.exists():
            shutil.rmtree(dest)
        if source.is_dir():
            shutil.copytree(source, dest)
        else:
            dest.mkdir(parents=True)
            shutil.copy2(source, dest / source.name)
        runtime, entry = runtimes.detect(dest)
        if not runtime or not entry:
            print("مش لاقي ملف التشغيل في المشروع")
            return 1
        existing = store.find(slug)
        if existing:
            store.update_bot(existing["id"], entry=entry, runtime=runtime)
            print(f"حدّثت {slug}: {entry} [{runtime}]")
        else:
            store.add_bot(slug, name, entry, runtime, None)
            print(f"نشرت {slug}: {entry} [{runtime}]")
        return 0
    if cmd == "list":
        for bot in store.bots():
            print(f"{bot['id']:>3} {bot['slug']:<20} {bot['runtime']:<7} {bot['entry']:<16} {bot['status']}")
        return 0
    if cmd == "logs" and len(argv) >= 2:
        bot = store.find(argv[1])
        if not bot:
            print("مفيش بوت بالاسم ده")
            return 1
        lines = int(argv[2]) if len(argv) > 2 else 40
        path = cfg.bots_dir / bot["slug"] / "bot.log"
        text = path.read_text("utf-8", "replace") if path.exists() else "(مفيش لوج)"
        print("\n".join(text.splitlines()[-lines:]))
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
