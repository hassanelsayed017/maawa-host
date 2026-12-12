#!/usr/bin/env python3
"""مأوى — تشغيل البوت: python3 run.py"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from maawa.app import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
