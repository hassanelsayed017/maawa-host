"""اللغات: كشف نوع المشروع، أمر التشغيل، التبعيات، والبناء."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Optional

# اسم اللغة -> (البرنامج المطلوب، أمر إصدار النسخة)
BINARIES = {
    "python": ("python3", ["python3", "--version"]),
    "node": ("node", ["node", "--version"]),
    "php": ("php", ["php", "--version"]),
    "go": ("go", ["go", "version"]),
    "ruby": ("ruby", ["ruby", "--version"]),
    "java": ("java", ["java", "-version"]),
    "bash": ("bash", ["bash", "--version"]),
}

LABELS = {
    "python": "Python",
    "node": "Node.js",
    "php": "PHP",
    "go": "Go",
    "ruby": "Ruby",
    "java": "Java",
    "bash": "Bash",
}

# ملفات التشغيل المحتملة لكل لغة
ENTRIES = {
    "python": ("main.py", "bot.py", "app.py", "run.py", "start.py"),
    "node": ("index.js", "bot.js", "main.js", "app.js", "server.js"),
    "php": ("index.php", "bot.php", "main.php", "run.php"),
    "go": ("main.go",),
    "ruby": ("main.rb", "bot.rb", "app.rb", "run.rb"),
    "bash": ("run.sh", "start.sh", "bot.sh", "main.sh"),
}

GLOBS = {
    "python": "*.py",
    "node": "*.js",
    "php": "*.php",
    "go": "*.go",
    "ruby": "*.rb",
    "bash": "*.sh",
}

DEPS = {
    "python": ("requirements.txt", None),  # بيعتمد على pip جوه venv
    "node": ("package.json", ["npm", "install", "--omit=dev", "--no-audit", "--no-fund"]),
    "php": ("composer.json", ["composer", "install", "--no-interaction"]),
    "ruby": ("Gemfile", ["bundle", "install"]),
}

PROBE_CACHE: dict[str, tuple[bool, str]] = {}


def probe(runtime: str) -> tuple[bool, str]:
    """هل البرنامج موجود على السيرفر؟ (نسخة أو رسالة الخطأ)"""
    if runtime in PROBE_CACHE:
        return PROBE_CACHE[runtime]
    binary, cmd = BINARIES[runtime]
    if shutil.which(binary) is None:
        PROBE_CACHE[runtime] = (False, "مش متسطب على السيرفر")
        return PROBE_CACHE[runtime]
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
        text = (out.stdout or out.stderr or "").strip().splitlines()
        PROBE_CACHE[runtime] = (True, text[0] if text else "موجود")
    except (OSError, subprocess.SubprocessError) as exc:
        PROBE_CACHE[runtime] = (False, str(exc))
    return PROBE_CACHE[runtime]


def probe_all() -> dict[str, tuple[bool, str]]:
    return {name: probe(name) for name in BINARIES}


def detect(bot_dir: Path) -> tuple[Optional[str], Optional[str]]:
    """يرجّع (اللغة، ملف التشغيل) أو (None, None)."""
    manifest = bot_dir / "maawa.json"
    if manifest.exists():
        try:
            data = json.loads(manifest.read_text(encoding="utf-8"))
            entry = str(data.get("entry") or "")
            runtime = str(data.get("runtime") or "").lower()
            if entry and (bot_dir / entry).exists():
                if not runtime:
                    runtime = _runtime_for_suffix(entry) or "python"
                return runtime, entry
        except (OSError, ValueError, AttributeError):
            pass

    # جرة جافا جاهزة
    jars = sorted(bot_dir.glob("*.jar"))
    if jars:
        return "java", jars[0].name

    for runtime, names in ENTRIES.items():
        for name in names:
            if (bot_dir / name).exists():
                return runtime, name

    # جافا سورس
    for candidate in ("Main.java", "src/Main.java"):
        if (bot_dir / candidate).exists():
            return "java", candidate

    # لو فيه ملف واحد بس من نوع معروف
    for runtime, pattern in GLOBS.items():
        files = sorted(p for p in bot_dir.glob(pattern) if p.is_file())
        if len(files) == 1:
            return runtime, files[0].name

    # package.json بيقول الملف الرئيسي
    package = bot_dir / "package.json"
    if package.exists():
        try:
            main = str(json.loads(package.read_text(encoding="utf-8")).get("main") or "index.js")
            if (bot_dir / main).exists():
                return "node", main
        except (OSError, ValueError, AttributeError):
            pass
    return None, None


def _runtime_for_suffix(name: str) -> Optional[str]:
    suffix = Path(name).suffix.lower()
    return {
        ".py": "python",
        ".js": "node",
        ".mjs": "node",
        ".cjs": "node",
        ".php": "php",
        ".go": "go",
        ".rb": "ruby",
        ".java": "java",
        ".jar": "java",
        ".sh": "bash",
    }.get(suffix)


def python_binary(bot_dir: Path) -> str:
    venv = bot_dir / ".venv" / "bin" / "python"
    return str(venv) if venv.exists() else "python3"


def build_steps(runtime: str, bot_dir: Path, entry: str) -> list[list[str]]:
    """خطوات بتتنفذ قبل التشغيل (تجميع)."""
    if runtime == "go":
        binary = bot_dir / ".maawa-app"
        if binary.exists():
            return []
        return [["go", "build", "-o", ".maawa-app", "."]]
    if runtime == "java" and entry.endswith(".java"):
        classes = bot_dir / ".maawa-classes"
        if classes.exists():
            return []
        return [["javac", "-d", ".maawa-classes", entry]]
    return []


def heap_mb(mem_limit_mb: int) -> int:
    """سقف الهيب للبوت: 75% من حد الذاكرة المخصص، وبحد أدنى 96 ميجا."""
    return max(96, int(mem_limit_mb * 0.75))


def run_command(runtime: str, bot_dir: Path, entry: str, mem_limit_mb: int = 384) -> list[str]:
    if runtime == "python":
        return [python_binary(bot_dir), "-u", entry]
    heap = heap_mb(mem_limit_mb)
    if runtime == "node":
        # من غير السطر ده V8 بيحجز مساحة عنوان أكبر من حدنا ويموت بـ FatalProcessOutOfMemory
        return ["node", f"--max-old-space-size={heap}", entry]
    if runtime == "php":
        return ["php", "-d", f"memory_limit={heap}M", entry]
    if runtime == "ruby":
        return ["ruby", entry]
    if runtime == "bash":
        return ["bash", entry]
    if runtime == "go":
        return [str(bot_dir / ".maawa-app")]
    if runtime == "java":
        jvm = [f"-Xmx{heap}m", f"-Xms{min(32, heap)}m", "-XX:MaxMetaspaceSize=128m"]
        if entry.endswith(".jar"):
            return ["java", *jvm, "-jar", entry]
        return ["java", *jvm, "-cp", ".maawa-classes", Path(entry).stem]
    return [python_binary(bot_dir), "-u", entry]


def deps_command(runtime: str, bot_dir: Path) -> Optional[list[str]]:
    """أمر تنزيل التبعيات لو المشروع فيه ملف تبعيات."""
    if runtime == "python":
        req = bot_dir / "requirements.txt"
        if not req.exists():
            return None
        venv = bot_dir / ".venv"
        return ["__python_deps__", str(venv), str(req)]
    spec = DEPS.get(runtime)
    if not spec:
        return None
    marker, cmd = spec
    if not (bot_dir / marker).exists():
        return None
    if cmd is None or shutil.which(cmd[0]) is None:
        return None
    return cmd


def install_deps(runtime: str, bot_dir: Path, log_path: Path, timeout: int = 300) -> tuple[bool, str]:
    cmd = deps_command(runtime, bot_dir)
    if not cmd:
        return True, ""
    if cmd[0] == "__python_deps__":
        venv = Path(cmd[1])
        try:
            if not venv.exists():
                subprocess.run(
                    ["python3", "-m", "venv", str(venv)],
                    cwd=str(bot_dir),
                    capture_output=True,
                    timeout=120,
                )
            cmd = [str(venv / "bin" / "pip"), "install", "-r", cmd[2]]
        except (OSError, subprocess.SubprocessError) as exc:
            return False, f"مش قادر أعمل بيئة بايثون: {exc}"
    try:
        out = subprocess.run(
            cmd,
            cwd=str(bot_dir),
            capture_output=True,
            text=True,
            timeout=timeout,
            env={**os.environ, "HOME": str(bot_dir)},
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return False, f"فشل تنزيل التبعيات: {exc}"
    try:
        with open(log_path, "a", encoding="utf-8") as fh:
            fh.write(f"\n[maawa] $ {' '.join(cmd)}\n")
            fh.write((out.stdout or "")[-4000:])
            fh.write((out.stderr or "")[-4000:])
    except OSError:
        pass
    if out.returncode != 0:
        return False, f"تنزيل التبعيات فشل (كود {out.returncode})"
    return True, ""


def build(runtime: str, bot_dir: Path, entry: str, log_path: Path, timeout: int = 300) -> tuple[bool, str]:
    for cmd in build_steps(runtime, bot_dir, entry):
        if shutil.which(cmd[0]) is None:
            return False, f"محتاج {cmd[0]} عشان أبني المشروع ومش متسطب"
        try:
            out = subprocess.run(
                cmd,
                cwd=str(bot_dir),
                capture_output=True,
                text=True,
                timeout=timeout,
                env={**os.environ, "HOME": str(bot_dir)},
            )
        except (OSError, subprocess.SubprocessError) as exc:
            return False, f"فشل البناء: {exc}"
        try:
            with open(log_path, "a", encoding="utf-8") as fh:
                fh.write(f"\n[maawa] $ {' '.join(cmd)}\n")
                fh.write((out.stdout or "")[-4000:])
                fh.write((out.stderr or "")[-4000:])
        except OSError:
            pass
        if out.returncode != 0:
            return False, f"البناء فشل (كود {out.returncode}) — شوف اللوج"
    return True, ""


def child_env_extra(runtime: str, mem_limit_mb: int) -> dict:
    """متغيرات بيئة بتحدد سقف الذاكرة لبعض اللغات."""
    heap = heap_mb(mem_limit_mb)
    if runtime == "go":
        return {"GOMEMLIMIT": f"{heap}MiB"}
    if runtime == "ruby":
        return {"RUBY_GC_HEAP_GROWTH_FACTOR": "1.1", "RUBY_GC_MALLOC_LIMIT": str(heap * 1024 * 1024)}
    return {}
