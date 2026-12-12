"""ffmpeg operations behind the montage bot."""
import array
import json
import math
import os
import re
import shutil
import subprocess
import sys

try:                       # اتشال من بايثون 3.13، بنستخدمه لو موجود
    import audioop
except Exception:          # pragma: no cover
    audioop = None

def _pick(*candidates):
    for c in candidates:
        if c and os.path.exists(c):
            return c
    return candidates[-1]


def _find_ffmpeg():
    if os.environ.get("FFMPEG"):
        return os.environ["FFMPEG"]
    w = shutil.which("ffmpeg")
    if w:
        return w
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return "/opt/instinct/media/bin/ffmpeg"


FFMPEG = _find_ffmpeg()
FFPROBE = os.environ.get("FFPROBE") or shutil.which("ffprobe") or "/opt/instinct/media/bin/ffprobe"
FONT_BOLD = _pick(
    os.environ.get("MONTAGE_FONT_BOLD", ""),
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "fonts", "NotoSansArabic-Bold.ttf"),
    "/usr/share/fonts/truetype/noto/NotoSansArabic-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    "/usr/share/fonts/truetype/freefont/FreeSansBold.ttf",
)
FONT_REG = _pick(
    os.environ.get("MONTAGE_FONT_REG", ""),
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "fonts", "NotoSansArabic-Regular.ttf"),
    "/usr/share/fonts/truetype/noto/NotoSansArabic-Regular.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    "/usr/share/fonts/truetype/freefont/FreeSans.ttf",
)


class MontageError(Exception):
    pass


def run(args, timeout=2400):
    p = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
    if p.returncode != 0:
        tail = (p.stderr or "").strip().splitlines()[-6:]
        raise MontageError(" | ".join(tail)[:600])
    return p


def _probe_via_ffmpeg(path):
    """Fallback when ffprobe is not installed: parse `ffmpeg -i` stderr."""
    p = subprocess.run([FFMPEG, "-hide_banner", "-i", path],
                       capture_output=True, text=True)
    err = p.stderr or ""
    out = {"streams": [], "format": {}}
    m = re.search(r"Duration: (\d+):(\d+):(\d+(?:\.\d+)?)", err)
    if m:
        h, mi, sec = m.groups()
        out["format"]["duration"] = str(int(h) * 3600 + int(mi) * 60 + float(sec))
    for line in err.splitlines():
        line = line.strip()
        if line.startswith("Stream #") and "Video:" in line:
            wm = re.search(r"(\d{2,5})x(\d{2,5})", line)
            if wm:
                out["streams"].append({"codec_type": "video",
                                       "codec_name": line.split("Video: ")[1].split(" ")[0].split(",")[0],
                                       "width": int(wm.group(1)), "height": int(wm.group(2))})
            else:
                out["streams"].append({"codec_type": "video",
                                       "codec_name": line.split("Video: ")[1].split(" ")[0].split(",")[0],
                                       "disposition": {"attached_pic": 0}})
        elif line.startswith("Stream #") and "Audio:" in line:
            out["streams"].append({"codec_type": "audio",
                                   "codec_name": line.split("Audio: ")[1].split(" ")[0].split(",")[0]})
    return out


def probe(path):
    if os.environ.get("FFPROBE") or shutil.which("ffprobe") or os.path.exists(FFPROBE):
        try:
            p = run([FFPROBE, "-v", "error", "-print_format", "json",
                     "-show_format", "-show_streams", path])
            return json.loads(p.stdout or "{}")
        except Exception:
            pass
    return _probe_via_ffmpeg(path)


def info(path):
    d = probe(path)
    streams = d.get("streams", [])
    v = next((s for s in streams if s.get("codec_type") == "video"
              and not (s.get("disposition") or {}).get("attached_pic")), None)
    a = next((s for s in streams if s.get("codec_type") == "audio"), None)
    try:
        dur = float(d.get("format", {}).get("duration") or 0)
    except (TypeError, ValueError):
        dur = 0.0
    if not dur:
        for s in (v, a):
            if s and s.get("duration"):
                try:
                    dur = max(dur, float(s["duration"]))
                except (TypeError, ValueError):
                    pass
    fps = 0.0
    if v and v.get("avg_frame_rate") and v["avg_frame_rate"] != "0/0":
        try:
            n, dd = v["avg_frame_rate"].split("/")
            fps = float(n) / float(dd)
        except (ValueError, ZeroDivisionError):
            fps = 0.0
    return {
        "duration": dur,
        "has_video": v is not None,
        "has_audio": a is not None,
        "width": int(v.get("width") or 0) if v else 0,
        "height": int(v.get("height") or 0) if v else 0,
        "vcodec": v.get("codec_name") if v else None,
        "acodec": a.get("codec_name") if a else None,
        "channels": int(a.get("channels") or 0) if a else 0,
        "channel_layout": (a.get("channel_layout") or "") if a else "",
        "fps": fps,
        "size": int(d.get("format", {}).get("size") or 0),
    }


def parse_time(text):
    """Accept 12, 12.5, 0:12, 00:12, 1:02:03 -> seconds."""
    t = str(text).strip().replace(",", ".").replace("٫", ".")
    if not t:
        raise MontageError("وقت فاضي")
    neg = t.startswith("-")
    t = t.lstrip("+-")
    parts = t.split(":")
    if len(parts) > 3:
        raise MontageError("وقت غلط: " + text)
    total = 0.0
    for p in parts:
        if p.strip() == "":
            raise MontageError("وقت غلط: " + text)
        total = total * 60 + float(p)
    return -total if neg else total


def fmt_time(sec):
    sec = max(0, int(round(sec)))
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    if h:
        return "%d:%02d:%02d" % (h, m, s)
    return "%02d:%02d" % (m, s)


def human_size(n):
    for unit in ("بايت", "كيلو", "ميجا", "جيجا"):
        if n < 1024 or unit == "جيجا":
            return ("%.1f %s" % (n, unit)) if unit != "بايت" else ("%d بايت" % n)
        n /= 1024.0


# -threads 4: x264 بيتختار عدد خيوط = عدد أنوية المضيف (48 هنا)، و1080p بيفشل
# على السيرفر الصغير ده (libx264: Generic error in an external library).
V_OUT = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
         "-threads", "4",
         "-pix_fmt", "yuv420p", "-movflags", "+faststart"]
A_OUT = ["-c:a", "aac", "-b:a", "128k", "-ar", "44100"]


def cut(src, start, end, out):
    meta = info(src)
    dur = meta["duration"]
    start = max(0.0, min(start, max(0.0, dur - 0.2)))
    end = min(end, dur) if end else dur
    if end - start < 0.2:
        raise MontageError("المدة غلط: النهاية لازم تكون بعد البداية")
    args = [FFMPEG, "-y", "-ss", "%.3f" % start, "-to", "%.3f" % end, "-i", src,
            "-map", "0:v:0?", "-map", "0:a:0?"] + _enc(meta, out) + [out]
    run(args)
    return out


def _audio_chain(factor):
    parts = []
    f = factor
    while f > 2.0:
        parts.append("atempo=2.0")
        f /= 2.0
    while f < 0.5:
        parts.append("atempo=0.5")
        f /= 0.5
    parts.append("atempo=%.6f" % f)
    return ",".join(parts)


def join(files, out):
    if len(files) < 2:
        raise MontageError("محتاج ملفين على الأقل")
    metas = [info(f) for f in files]
    base = next((m for m in metas if m["has_video"]), None)
    if base is None:                        # كله صوت: ندمج الصوت وخلاص
        return join_audio(files, out)
    w = base["width"] - (base["width"] % 2)
    h = base["height"] - (base["height"] % 2)
    fps = base["fps"] if 5 <= base["fps"] <= 60 else 30
    args = [FFMPEG, "-y"]
    for f in files:
        args += ["-i", f]
    chains, labels = [], []
    for i, m in enumerate(metas):
        if m["has_video"]:
            chains.append(
                "[%d:v]scale=%d:%d:force_original_aspect_ratio=decrease,"
                "pad=%d:%d:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=%d,format=yuv420p[v%d]"
                % (i, w, h, w, h, int(round(fps)), i))
        else:
            chains.append(
                "color=c=black:s=%dx%d:r=%d,format=yuv420p[v%d]"
                % (w, h, int(round(fps)), i))
        if m["has_audio"]:
            chains.append("[%d:a]aresample=44100,aformat=sample_fmts=fltp:"
                          "channel_layouts=stereo[a%d]" % (i, i))
        else:
            chains.append("anullsrc=r=44100:cl=stereo[a%d]" % i)
        labels.append("[v%d][a%d]" % (i, i))
    graph = ";".join(chains) + ";" + "".join(labels) + \
        "concat=n=%d:v=1:a=1[vo][ao]" % len(files)
    args += ["-filter_complex", graph, "-map", "[vo]", "-map", "[ao]",
             "-shortest"] + V_OUT + A_OUT + [out]
    run(args)
    return out


def replace_audio(video, audio, out, mix=False, audio_gain=1.0, music_gain=0.8):
    vm = info(video)
    am = info(audio)
    if not am["has_audio"]:
        raise MontageError("الملف الصوتي مفيهوش صوت")
    if not vm["has_video"]:                 # صوت بس: نستبدل/نخلط الصوت
        if mix and vm["has_audio"]:
            graph = ("[1:a]volume=%.2f,aresample=44100[m];"
                     "[0:a]aresample=44100[o];"
                     "[o][m]amix=inputs=2:duration=first:dropout_transition=0[a]"
                     % music_gain)
            run([FFMPEG, "-y", "-i", video, "-i", audio, "-filter_complex", graph,
                 "-map", "[a]", "-c:a", "libmp3lame", "-b:a", "192k", out])
        else:
            run([FFMPEG, "-y", "-i", video, "-i", audio, "-map", "1:a:0",
                 "-c:a", "libmp3lame", "-b:a", "192k", "-shortest", out])
        return out
    if mix and vm["has_audio"]:
        graph = ("[1:a]volume=%.2f,aresample=44100[music];"
                 "[0:a]aresample=44100[orig];"
                 "[orig][music]amix=inputs=2:duration=first:dropout_transition=0[a]"
                 % music_gain)
        args = [FFMPEG, "-y", "-i", video, "-i", audio,
                "-filter_complex", graph, "-map", "0:v:0", "-map", "[a]",
                "-c:v", "copy", "-c:a", "aac", "-b:a", "160k", "-shortest", out]
    else:
        args = [FFMPEG, "-y", "-i", video, "-i", audio,
                "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy",
                "-c:a", "aac", "-b:a", "160k", "-shortest", out]
    run(args)
    return out


def extract_audio(src, out):
    m = info(src)
    if not m["has_audio"]:
        raise MontageError("الملف مفيهوش صوت")
    run([FFMPEG, "-y", "-i", src, "-vn", "-c:a", "libmp3lame", "-b:a", "192k", out])
    return out


TARGETS = {
    "mp4": "video", "mkv": "video", "webm": "video", "avi": "video", "mov": "video",
    "mp3": "audio", "wav": "audio", "m4a": "audio", "ogg": "audio", "aac": "audio",
}


def convert(src, target, out):
    target = target.lower().strip().lstrip(".")
    if target not in TARGETS:
        raise MontageError("صيغة مش مدعومة: " + target)
    m = info(src)
    kind = TARGETS[target]
    if kind == "audio":
        codec = {"mp3": ["-c:a", "libmp3lame", "-b:a", "192k"],
                 "wav": ["-c:a", "pcm_s16le"],
                 "m4a": ["-c:a", "aac", "-b:a", "192k"],
                 "ogg": ["-c:a", "libvorbis", "-q:a", "5"],
                 "aac": ["-c:a", "aac", "-b:a", "192k"]}[target]
        if not m["has_audio"]:
            raise MontageError("الملف مفيهوش صوت")
        run([FFMPEG, "-y", "-i", src, "-vn"] + codec + [out])
        return out
    if target == "mkv" and m["has_video"]:
        run([FFMPEG, "-y", "-i", src, "-map", "0:v:0", "-map", "0:a:0?",
             "-c", "copy", out])
        return out
    if target == "webm":
        args = [FFMPEG, "-y", "-i", src, "-map", "0:v:0?", "-map", "0:a:0?",
                "-c:v", "libvpx-vp9", "-crf", "32", "-b:v", "0",
                "-row-mt", "1", "-cpu-used", "5", "-pix_fmt", "yuv420p"]
        if m["has_audio"]:
            args += ["-c:a", "libopus", "-b:a", "96k"]
        run(args + [out])
        return out
    if target == "avi":
        run([FFMPEG, "-y", "-i", src, "-map", "0:v:0?", "-map", "0:a:0?",
             "-c:v", "mpeg4", "-q:v", "5"] +
            (["-c:a", "libmp3lame", "-b:a", "128k"] if m["has_audio"] else []) + [out])
        return out
    # mp4 / mov
    if m["has_video"]:
        run([FFMPEG, "-y", "-i", src, "-map", "0:v:0", "-map", "0:a:0?"] + V_OUT + A_OUT + [out])
    else:
        run([FFMPEG, "-y", "-i", src, "-vn", "-c:a", "aac", "-b:a", "192k", out])
    return out


def compress(src, target_mb, out):
    m = info(src)
    if not m["has_video"]:
        return compress_audio(src, target_mb, out)
    dur = m["duration"]
    if dur <= 0:
        raise MontageError("مش قادر أقرا مدة الملف")
    target_bytes = target_mb * 1024 * 1024
    total_kbps = (target_bytes * 8 / dur) / 1000.0
    audio_kbps = 96 if m["has_audio"] else 0
    video_kbps = total_kbps * 0.94 - audio_kbps  # headroom for container overhead
    if video_kbps < 120:
        video_kbps = 120
    logbase = out + ".2pass"
    common = [FFMPEG, "-y", "-i", src, "-map", "0:v:0", "-c:v", "libx264",
              "-preset", "veryfast", "-b:v", "%dk" % int(video_kbps),
              "-maxrate", "%dk" % int(video_kbps * 1.3),
              "-bufsize", "%dk" % int(video_kbps * 2),
              "-pix_fmt", "yuv420p", "-passlogfile", logbase]
    run(common + ["-pass", "1", "-an", "-f", "mp4", os.devnull])
    args = common + ["-pass", "2"]
    args += (["-c:a", "aac", "-b:a", "%dk" % audio_kbps] if m["has_audio"] else ["-an"])
    run(args + ["-movflags", "+faststart", out])
    for suffix in ("-0.log", "-0.log.mbtree", ".2pass-0.log"):
        try:
            os.remove(logbase + suffix)
        except OSError:
            pass
    return out


def speed(src, factor, out):
    if not (0.1 <= factor <= 10):
        raise MontageError("السرعة لازم تكون بين 0.1 و 10")
    m = info(src)
    vf = "setpts=%.6f*PTS" % (1.0 / factor)
    if not m["has_video"]:
        if not m["has_audio"]:
            raise MontageError("الملف مفيهوش صوت ولا صورة")
        run([FFMPEG, "-y", "-i", src, "-filter_complex",
             "[0:a]%s[a]" % _audio_chain(factor), "-map", "[a]",
             "-c:a", "libmp3lame", "-b:a", "192k", out])
        return out
    args = [FFMPEG, "-y", "-i", src]
    if m["has_audio"]:
        args += ["-filter_complex",
                 "[0:v]%s[v];[0:a]%s[a]" % (vf, _audio_chain(factor)),
                 "-map", "[v]", "-map", "[a]"]
    else:
        args += ["-vf", vf, "-map", "0:v:0"]
    run(args + V_OUT + (A_OUT if m["has_audio"] else []) + [out])
    return out


def vertical(src, out, mode="blur", w=1080, h=1920):
    m = info(src)
    if not m["has_video"]:
        raise MontageError("الملف مفيهوش فيديو")
    if mode == "crop":
        cw = int(m["height"] * 9 / 16)
        cw -= cw % 2
        graph = ("[0:v]crop=%d:ih:(iw-%d)/2:0,scale=%d:%d,setsar=1[v]"
                 % (cw, cw, w, h))
    else:
        graph = ("[0:v]scale=%d:%d:force_original_aspect_ratio=increase,"
                 "crop=%d:%d,boxblur=20:2[bg];"
                 "[0:v]scale=%d:%d:force_original_aspect_ratio=decrease[fg];"
                 "[bg][fg]overlay=(W-w)/2:(H-h)/2,setsar=1[v]"
                 % (w, h, w, h, w, h))
    args = [FFMPEG, "-y", "-i", src, "-filter_complex", graph,
            "-map", "[v]", "-map", "0:a:0?"] + V_OUT + A_OUT + [out]
    run(args)
    return out


def _escape_filter_text(s):
    return (s.replace("\\", "\\\\").replace(":", "\\:")
             .replace("'", "\\'").replace("%", "\\%"))


def title(src, text, out, subtitle="", seconds=6.0, fontsize=None):
    m = info(src)
    if not m["has_video"]:
        raise MontageError("الملف مفيهوش فيديو")
    dur = m["duration"] or seconds
    seconds = min(seconds, dur)
    h = m["height"] or 720
    fs = fontsize or max(20, int(h * 0.055))
    fss = max(16, int(fs * 0.62))
    box = "box=1:boxcolor=black@0.55:boxborderw=%d" % max(8, int(fs * 0.35))
    alpha = "if(lt(t,0.4),t/0.4,if(lt(t,%.2f),1,max(0,(%.2f-t)/0.4)))" % (
        seconds - 0.4, seconds)
    draw = ("drawtext=fontfile=%s:text='%s':fontcolor=white:fontsize=%d:%s:"
            "x=(w-text_w)/2:y=h*0.70-text_h/2:alpha='%s'"
            % (FONT_BOLD, _escape_filter_text(text), fs, box, alpha))
    if subtitle.strip():
        draw += (",drawtext=fontfile=%s:text='%s':fontcolor=white:fontsize=%d:"
                 "box=1:boxcolor=black@0.45:boxborderw=%d:"
                 "x=(w-text_w)/2:y=h*0.70+%d:alpha='%s'"
                 % (FONT_REG, _escape_filter_text(subtitle.strip()), fss,
                    max(6, int(fss * 0.3)), int(fs * 1.05), alpha))
    args = [FFMPEG, "-y", "-i", src, "-vf", draw,
            "-map", "0:v:0", "-map", "0:a:0?"] + V_OUT + A_OUT + [out]
    run(args)
    return out


def thumb(src, out, at=1.0):
    m = info(src)
    t = min(at, max(0.0, (m["duration"] or 2) / 3.0))
    run([FFMPEG, "-y", "-ss", "%.2f" % t, "-i", src, "-frames:v", "1", out])
    return out


# ------------------------------------------------------------ كشف التكرار
DUP_HOP = 0.01          # دقة التحليل: 10 ملّي ثانية
DUP_RATE = 8000


def _pcm_mono(src, rate=DUP_RATE, af=None):
    """الصوت خام مونو 16-بت، من غير ملفات وسيطة."""
    args = [FFMPEG, "-v", "error", "-nostdin", "-i", src, "-vn",
            "-ac", "1", "-ar", str(rate)]
    if af:
        args += ["-af", af]
    p = subprocess.run(args + ["-f", "s16le", "-"],
                       capture_output=True, timeout=1800)
    if p.returncode != 0 or not p.stdout:
        raise MontageError("مش قادر أقرا الصوت من الملف ده")
    raw = p.stdout
    return raw[:len(raw) - (len(raw) % 2)]


def _envelope(raw, rate=DUP_RATE, hop=DUP_HOP):
    """طاقة الصوت (RMS) كل 10 ملّي ثانية."""
    step = max(2, int(round(rate * hop)) * 2)
    env = []
    if audioop is not None:
        rms = audioop.rms
        for i in range(0, len(raw) - step + 1, step):
            env.append(rms(raw[i:i + step], 2))
        return env
    pcm = array.array("h")
    pcm.frombytes(raw)
    if sys.byteorder == "big":
        pcm.byteswap()
    n = step // 2
    for i in range(0, len(pcm) - n + 1, n):
        s = 0
        for v in pcm[i:i + n]:
            s += v * v
        env.append(int(math.sqrt(s / n)))
    return env


def _corr_profile(x, d, w):
    """ارتباط بيرسون بين x[p:p+w] و x[p+d:p+d+w] لكل p — بجمع متحرك O(1)."""
    n = len(x)
    last = n - d - w
    if last < 0:
        return []
    px = [0.0] * (n + 1)
    pxx = [0.0] * (n + 1)
    for i, v in enumerate(x):
        px[i + 1] = px[i] + v
        pxx[i + 1] = pxx[i] + v * v
    c = 0.0
    for k in range(w):
        c += x[k] * x[k + d]
    out = []
    inv = 1.0 / w
    for p in range(last + 1):
        if p:
            c -= x[p - 1] * x[p - 1 + d]
            c += x[p + w - 1] * x[p + w - 1 + d]
        s1 = (px[p + w] - px[p]) * inv
        s2 = (px[p + d + w] - px[p + d]) * inv
        v1 = (pxx[p + w] - pxx[p]) * inv - s1 * s1
        v2 = (pxx[p + d + w] - pxx[p + d]) * inv - s2 * s2
        if v1 <= 1e-9 and v2 <= 1e-9:
            out.append(1.0 if abs(s1 - s2) < 60 else 0.0)
        elif v1 <= 1e-9 or v2 <= 1e-9:
            out.append(0.0)
        else:
            out.append((c * inv - s1 * s2) / math.sqrt(v1 * v2))
    return out


def _refine_edges(x, d, a, b, win=5):
    """نضبط بداية ونهاية المقطع المتكرر على أطرافه الحقيقية."""
    n = len(x)

    def sim(p):
        if p < 0 or p + d + win > n:
            return 0.0
        num = den1 = den2 = 0.0
        for t in range(win):
            u = x[p + t]
            v = x[p + d + t]
            num += u * v
            den1 += u * u
            den2 += v * v
        if den1 <= 0 or den2 <= 0:
            return 0.0
        return num / math.sqrt(den1 * den2)

    guard = 0
    while a > 0 and sim(a - 1) >= 0.9 and guard < 4000:
        a -= 1
        guard += 1
    guard = 0
    while b + 1 <= n - d and sim(b) >= 0.9 and guard < 4000:
        b += 1
        guard += 1
    while b - a > win and sim(b - 1) < 0.6:
        b -= 1
    while b - a > win and sim(a) < 0.6:
        a += 1
    return a, b


def _quantize(v):
    """كل قيمة -> ربعها (0..3) بالنسبة لتوزيع الملف كله."""
    n = len(v)
    order = sorted(v)
    q1, q2, q3 = order[n // 4], order[n // 2], order[3 * n // 4]
    return [0 if x < q1 else 1 if x < q2 else 2 if x < q3 else 3 for x in v]


def _pcm_array(raw):
    x = array.array("h")
    x.frombytes(raw)
    if sys.byteorder == "big":
        x.byteswap()
    return x


def _wave_sim(x, d, p, win):
    """تشابه العينة نفسها (مش الطاقة) بين x[p:p+win] و x[p+d:p+d+win]."""
    if p < 0 or d <= 0 or p + d + win > len(x):
        return 0.0
    num = den1 = den2 = 0.0
    for t in range(win):
        u = x[p + t]
        v = x[p + d + t]
        num += u * v
        den1 += u * u
        den2 += v * v
    if den1 <= 0 and den2 <= 0:
        return 1.0                      # سكوت قصاد سكوت
    if den1 <= 0 or den2 <= 0:
        return 0.0
    return num / math.sqrt(den1 * den2)


def _best_lag(x, d, p, span=120, win=1600):
    """أدق إزاحة على مستوى العينة نفسها حوالين d (±15 ملّي ثانية)."""
    best, bd = -2.0, d
    for cand in range(max(1, d - span), d + span + 1, 4):
        v = _wave_sim(x, cand, p, win)
        if v > best:
            best, bd = v, cand
    for cand in range(max(1, bd - 4), bd + 5):
        v = _wave_sim(x, cand, p, win)
        if v > best:
            best, bd = v, cand
    return bd, best


def _wave_refine(x, d, a, b, step=160, win=800, hi=0.85):
    """بيضبط بداية ونهاية المقطع المتكرر من الصوت نفسه (±20 ملّي ثانية)."""
    def s(p):
        return _wave_sim(x, d, p, win)

    guard = 0
    while b - a > 2 * win and s(a) < hi and guard < 20000:
        a += step
        guard += 1
    guard = 0
    while b - a > 2 * win and s(b - win) < hi and guard < 20000:
        b -= step
        guard += 1
    guard = 0
    while a - step >= 0 and s(a - step) >= hi and guard < 20000:
        a -= step
        guard += 1
    guard = 0
    while b + step + d < len(x) and s(b) >= hi and guard < 20000:
        b += step
        guard += 1
    return a, b


def find_repeat(src, min_len=0.8, min_lag=1.0, max_lag=180.0, thresh=0.85):
    """بيلاقي مقطع صوت متكرر مرتين ويرجّع dict فيه بدايته ومدة، أو None.

    الخطوات: منحنى طاقة كامل + منحنى طاقة في النطاق العالي (1600-3600 هرتز)،
    إطارات 50 ملّي ثانية، كل إطار 4 بت (ربعين لكل نطاق)، وبندوّر على إزاحة
    بتتكرر فيها نفس كلمات 8 إطارات. الإزاحة اللي بتاخد أكبر عدد أصوات
    بنأكّدها بارتباط بيرسون على منحنى الطاقة بدقة 10 ملّي ثانية، وبعدين
    بنحدّد حدود المقطع، ونتأكد إن النطاق العالي بيتكرر برضه.
    """
    raw = _pcm_mono(src)
    pcm = _pcm_array(raw)
    env = _envelope(raw)
    env_hi = _envelope(_pcm_mono(src, af="highpass=f=1600,lowpass=f=3600"))
    n = min(len(env), len(env_hi))
    if not n:
        raise MontageError("الملف مفيهوش صوت")
    env, env_hi = env[:n], env_hi[:n]
    hop = DUP_HOP
    if n < int(round((2 * min_len + min_lag) / hop)):
        raise MontageError("الملف قصير أوي — محتاج على الأقل %s"
                           % fmt_time(2 * min_len + min_lag))
    if max(env) <= 0:
        raise MontageError("الملف مفيهوش صوت")

    def smooth(x):
        out = [0.0] * n
        for i in range(n):
            a = x[i - 1] if i else x[0]
            b = x[i + 1] if i + 1 < n else x[-1]
            out[i] = (a + x[i] + b) / 3.0
        return out

    sm = smooth(env)
    sm_hi = smooth(env_hi)
    k = 5                                   # إطار البحث 50 ملّي ثانية
    f = [sum(sm[i:i + k]) / k for i in range(0, n - k + 1, k)]
    fh = [sum(sm_hi[i:i + k]) / k for i in range(0, n - k + 1, k)]
    M = min(len(f), len(fh))
    f, fh = f[:M], fh[:M]
    if M < 40:
        raise MontageError("الملف قصير أوي")
    code = [(a << 2) | b for a, b in zip(_quantize(f), _quantize(fh))]

    W = 8                                   # 8 إطارات × 4 بت = كلمة 32 بت
    words = {}
    for i in range(M - W + 1):
        w = 0
        first = code[i]
        uniform = True
        for j in range(W):
            c = code[i + j]
            if c != first:
                uniform = False
            w = (w << 4) | c
        if uniform:                         # سكوت أو نغمة ثابتة: مبتقولش حاجة
            continue
        words.setdefault(w, []).append(i)

    minsep = max(2, int(round(min_lag / (hop * k))))
    maxsep = int(round(max_lag / (hop * k)))
    votes = {}
    pairs = 0
    for ps in words.values():
        if len(ps) < 2 or len(ps) > 40:
            continue
        for i in range(len(ps)):
            for j in range(i + 1, len(ps)):
                d = ps[j] - ps[i]
                if minsep <= d <= maxsep:
                    votes[d] = votes.get(d, 0) + 1
                    pairs += 1
        if pairs > 400000:
            break
    if not votes:
        return None

    # ناخد قمم متباعدة (كل إزاحة مختلفة) مش أعلى مجموع
    picks = []
    for d, c in sorted(votes.items(), key=lambda kv: (-kv[1], kv[0])):
        if c < 4 or len(picks) >= 6:
            break
        if any(abs(d - t) <= 4 for t in picks):
            continue
        picks.append(d)
    w10 = int(round(0.5 / hop))
    min_frames = int(round(min_len / hop))
    for d50 in picks:
        d0 = d50 * k
        best = None
        for delta in range(-k - 2, k + 3):
            d = d0 + delta
            if d < minsep * k or d + min_frames >= n:
                continue
            prof = _corr_profile(sm, d, w10)
            if not prof:
                continue
            acc = 0.0
            start = 0
            best_sum = -1e9
            span = None
            for p, r in enumerate(prof):
                v = r - thresh
                if acc <= 0:
                    acc = v
                    start = p
                else:
                    acc += v
                if acc > best_sum:
                    best_sum = acc
                    span = (start, p)
            if span and (best is None or best_sum > best[0]):
                best = (best_sum, d, span, prof)
        if not best:
            continue
        _sum, d, (p0, p1), prof = best
        a, b = p0, p1 + w10
        if b - a < min_frames:
            continue
        if d < (b - a):                     # النسختين متراكبين — مش تكرار واضح
            continue
        if a + d + (b - a) > n:
            continue
        prof_hi = _corr_profile(sm_hi, d, w10)
        if not prof_hi:
            continue
        hi_mean = sum(prof_hi[p0:p1 + 1]) / max(1, p1 - p0 + 1)
        if hi_mean < 0.5:                   # الطاقة بس اتشابهت، مش الصوت نفسه
            continue

        # تأكيد على مستوى العينة نفسها، وضبط الحدود بيها
        p_mid = ((a + b) // 2) * 80
        d_s, _best = _best_lag(pcm, d * 80, max(0, p_mid - 800), span=120)
        a_s, b_s = _wave_refine(pcm, d_s, a * 80, b * 80)
        if (b_s - a_s) < min_frames * 80:
            continue
        checks = []
        for frac in (0.08, 0.3, 0.5, 0.7, 0.92):
            pos = int(a_s + (b_s - a_s) * frac)
            checks.append(_wave_sim(pcm, d_s, pos, 800))
        wave = sum(checks) / len(checks)
        if wave < 0.85:                     # مش نفس الصوت — تشابه طاقة وخلاص
            continue
        return {
            "start1": a_s / float(DUP_RATE),
            "start2": (a_s + d_s) / float(DUP_RATE),
            "length": (b_s - a_s) / float(DUP_RATE),
            "lag": d_s / float(DUP_RATE),
            "score": sum(prof[p0:p1 + 1]) / max(1, p1 - p0 + 1),
            "hi_score": hi_mean,
            "wave_score": wave,
        }
    return None


def cut_repeat(src, start2, length, out, fade=0.2):
    """بيشيل النسخة التانية من المقطع المتكرر (صوت + صورة) بكرّس فيد قصير."""
    m = info(src)
    dur = m["duration"]
    a = max(0.0, float(start2))
    b = min(dur, float(start2) + float(length))
    if b - a < 0.2:
        raise MontageError("المقطع اللي هيتشال قصير أوي")
    tail = dur - b
    has_v, has_a = m["has_video"], m["has_audio"]
    if not has_v and not has_a:
        raise MontageError("الملف مفيهوش صوت ولا صورة")

    if tail <= 0.08:                        # التكرار في آخر الملف — قص وخلاص
        args = [FFMPEG, "-y", "-ss", "0", "-to", "%.3f" % a, "-i", src,
                "-map", "0:v:0?", "-map", "0:a:0?"] + V_OUT + A_OUT + [out]
        run(args)
        return out

    d = min(fade, max(0.06, a * 0.4), max(0.06, tail * 0.4))
    # xfade بيرفض أي مصدر مش ثابت المعدل ("inputs needs to be a constant frame rate;
    # current rate of 1/0 is invalid")، والمقاطع المقصوصة بتفقد معدلها، فبنثبّته بنفسنا.
    fps = int(round(m["fps"])) if 5 <= (m["fps"] or 0) <= 120 else 30

    if has_v and has_a:
        graph = (
            "[0:v]trim=start=0:end=%.3f,setpts=PTS-STARTPTS,fps=%d,setsar=1,format=yuv420p[v0];"
            "[0:v]trim=start=%.3f:end=%.3f,setpts=PTS-STARTPTS,fps=%d,setsar=1,format=yuv420p[v1];"
            "[v0][v1]xfade=transition=fade:duration=%.3f:offset=%.3f[v];"
            "[0:a]atrim=start=0:end=%.3f,asetpts=PTS-STARTPTS,aresample=44100,"
            "aformat=sample_fmts=fltp:channel_layouts=stereo[a0];"
            "[0:a]atrim=start=%.3f:end=%.3f,asetpts=PTS-STARTPTS,aresample=44100,"
            "aformat=sample_fmts=fltp:channel_layouts=stereo[a1];"
            "[a0][a1]acrossfade=d=%.3f:c1=tri:c2=tri[a]"
            % (a, fps, b, dur, fps, d, a - d, a, b, dur, d))
        run([FFMPEG, "-y", "-i", src, "-filter_complex", graph,
             "-map", "[v]", "-map", "[a]"] + V_OUT + A_OUT + [out])
    elif has_v:
        graph = (
            "[0:v]trim=start=0:end=%.3f,setpts=PTS-STARTPTS,fps=%d,setsar=1,format=yuv420p[v0];"
            "[0:v]trim=start=%.3f:end=%.3f,setpts=PTS-STARTPTS,fps=%d,setsar=1,format=yuv420p[v1];"
            "[v0][v1]xfade=transition=fade:duration=%.3f:offset=%.3f[v]"
            % (a, fps, b, dur, fps, d, a - d))
        run([FFMPEG, "-y", "-i", src, "-filter_complex", graph,
             "-map", "[v]"] + V_OUT + [out])
    else:
        graph = (
            "[0:a]atrim=start=0:end=%.3f,asetpts=PTS-STARTPTS,aresample=44100[a0];"
            "[0:a]atrim=start=%.3f:end=%.3f,asetpts=PTS-STARTPTS,aresample=44100[a1];"
            "[a0][a1]acrossfade=d=%.3f:c1=tri:c2=tri[a]"
            % (a, b, dur, d))
        run([FFMPEG, "-y", "-i", src, "-filter_complex", graph,
             "-map", "[a]", "-c:a", "libmp3lame", "-b:a", "192k", out])
    return out


# ------------------------------------------------------- صوت في آخر الفيديو
def mean_db(path, start=None, end=None):
    """متوسط وأقصى مستوى للصوت بالديسيبل (volumedetect)."""
    args = [FFMPEG, "-hide_banner", "-nostats"]
    if start is not None:
        args += ["-ss", "%.3f" % start]
    if end is not None:
        args += ["-to", "%.3f" % end]
    args += ["-i", path, "-vn", "-af", "volumedetect", "-f", "null", "-"]
    p = subprocess.run(args, capture_output=True, text=True, timeout=900)
    err = p.stderr or ""
    m = re.search(r"mean_volume:\s*(-?\d+(?:\.\d+)?) dB", err)
    x = re.search(r"max_volume:\s*(-?\d+(?:\.\d+)?) dB", err)
    if not m:
        return None, None
    return float(m.group(1)), (float(x.group(1)) if x else None)


def _stereo(m):
    """فلتر تحويل ستيريو بيحافظ على المستوى (mono->stereo في ffmpeg بينزل 3 dB)."""
    ch = m.get("channels") or 0
    if ch == 1:
        return "pan=stereo|c0=c0|c1=c0"
    if ch == 2:
        return "pan=stereo|c0=c0|c1=c1"
    return "aformat=channel_layouts=stereo"


def append_audio(video, clip, out, pause=0.5, stats=None):
    """بيلزق مقطع صوت في آخر الفيديو: بمستوى زي باقي الفيديو، بسكتة قصيرة،
    وبيمد آخر لقطة قد ما الصوت محتاج."""
    vm = info(video)
    cm = info(clip)
    if not cm["has_audio"]:
        raise MontageError("المقطع التاني مفيهوش صوت")
    vdur = vm["duration"]
    cdur = cm["duration"]
    if cdur <= 0.05:
        raise MontageError("مش قادر أقرا مدة المقطع الصوتي")
    if vdur <= 0:
        raise MontageError("مش قادر أقرا مدة الفيديو")

    base_db, base_max = mean_db(video)
    clip_db, clip_max = mean_db(clip)
    gain = 0.0
    if base_db is not None and clip_db is not None and base_db > -70 and clip_db > -70:
        gain = base_db - clip_db
        gain = max(-24.0, min(24.0, gain))

    total = vdur + pause + cdur
    ext = pause + cdur
    if not vm["has_video"]:                 # صوت بس: نلزق المقطع في آخر الصوت
        if not vm["has_audio"]:
            raise MontageError("الملف الأول مفيهوش صوت")
        graph = ("[0:a]aresample=44100,%s,apad=whole_dur=%.3f[a0];"
                 "anullsrc=r=44100:cl=stereo:d=%.3f[sil];"
                 "[1:a]aresample=44100,%s,volume=%.2fdB,"
                 "alimiter=level_in=1:level_out=1:limit=0.97[a1];"
                 "[a0][sil][a1]concat=n=3:v=0:a=1[a]"
                 % (_stereo(vm), vdur, pause, _stereo(cm), gain))
        run([FFMPEG, "-y", "-i", video, "-i", clip, "-filter_complex", graph,
             "-map", "[a]", "-c:a", "libmp3lame", "-b:a", "192k", out])
        if stats is not None:
            stats.update({"base_db": base_db, "clip_db": clip_db, "gain_db": gain,
                          "pause": pause, "clip_len": cdur, "total": total,
                          "clip_max": clip_max, "base_max": base_max})
        return out
    chain = [
        "[0:v]tpad=stop_mode=clone:stop_duration=%.3f,setsar=1,format=yuv420p[v]" % ext,
        "anullsrc=r=44100:cl=stereo:d=%.3f[sil]" % pause,
        "[1:a]aresample=44100,%s,volume=%.2fdB,"
        "alimiter=level_in=1:level_out=1:limit=0.97[a1]" % (_stereo(cm), gain),
    ]
    if vm["has_audio"]:
        chain.insert(1, "[0:a]aresample=44100,%s,apad=whole_dur=%.3f[a0]"
                        % (_stereo(vm), vdur))
        chain.append("[a0][sil][a1]concat=n=3:v=0:a=1[a]")
    else:
        chain.append("anullsrc=r=44100:cl=stereo:d=%.3f[a0]" % vdur)
        chain.append("[a0][sil][a1]concat=n=3:v=0:a=1[a]")
    graph = ";".join(chain)
    run([FFMPEG, "-y", "-i", video, "-i", clip, "-filter_complex", graph,
         "-map", "[v]", "-map", "[a]", "-t", "%.3f" % total] + V_OUT + A_OUT + [out])
    if stats is not None:
        stats.update({"base_db": base_db, "clip_db": clip_db, "gain_db": gain,
                      "pause": pause, "clip_len": cdur, "total": total,
                      "clip_max": clip_max, "base_max": base_max})
    return out


# ------------------------------------------------------ ترجمة محروقة على الفيديو
def _read_subtitle(path):
    """بيقرا ملف الترجمة بأي ترميز ويرجّعه UTF-8 نص."""
    raw = open(path, "rb").read()
    text = None
    for enc in ("utf-8-sig", "utf-16", "cp1256", "latin-1"):
        try:
            text = raw.decode(enc)
            break
        except (UnicodeDecodeError, UnicodeError):
            continue
    if text is None:
        raise MontageError("مش قادر أقرا ملف الترجمة")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return text


def subtitle_cues(path):
    """عدد أسطر الترجمة في الملف."""
    return len(re.findall(r"-->", _read_subtitle(path)))


def burn_subs(video, srt, out, fontsize=None, margin_v=None):
    """بيحرق ملف ترجمة (srt/vtt) على الصورة بخط عربي مقروء."""
    m = info(video)
    if not m["has_video"]:
        raise MontageError("الملف مفيهوش فيديو")
    text = _read_subtitle(srt)
    if "-->" not in text:
        raise MontageError("الملف ده مفيهوش ترجمة (محتاج srt فيه -->)")
    here = os.path.dirname(os.path.abspath(__file__))
    work = os.path.join(os.environ.get("MONTAGE_WORK") or os.path.join(here, "work"), "_subs")
    os.makedirs(work, exist_ok=True)
    clean = os.path.join(work, "sub_%d.srt" % int(abs(hash(text)) % 10 ** 9))
    with open(clean, "w", encoding="utf-8") as f:
        f.write(text)
    fontsdir = os.path.join(here, "fonts")
    h = m["height"] or 720
    fs = fontsize or max(16, int(round(h * 0.06)))
    mv = margin_v or max(10, int(round(h * 0.04)))
    style = ("FontName=Noto Sans Arabic,FontSize=%d,PrimaryColour=&H00FFFFFF,"
             "OutlineColour=&H00000000,BackColour=&H80000000,BorderStyle=1,"
             "Outline=2,Shadow=0,Alignment=2,MarginV=%d" % (fs, mv))
    vf = "subtitles=%s:fontsdir=%s:force_style='%s'" % (
        _filter_path(clean), _filter_path(fontsdir), style)
    args = [FFMPEG, "-y", "-i", video, "-vf", vf,
            "-map", "0:v:0", "-map", "0:a:0?"] + V_OUT + A_OUT + [out]
    try:
        run(args)
    finally:
        try:
            os.remove(clean)
        except OSError:
            pass
    return out


def _filter_path(p):
    """تهريب مسار لاستخدامه جوه فلتر ffmpeg."""
    return (p.replace("\\", "\\\\").replace(":", "\\:")
             .replace("'", "\\'").replace("[", "\\[").replace("]", "\\]")
             .replace(",", "\\,"))


# ---------------------------------------------------- تشغيل أي نوع على أي نوع
def _enc(meta, out):
    """مفاتيح الترميز على حسب نوع الناتج (فيديو أو صوت)."""
    low = out.lower()
    if low.endswith(".mp3"):
        return ["-vn", "-c:a", "libmp3lame", "-b:a", "192k"]
    if low.endswith(".m4a"):
        return ["-vn", "-c:a", "aac", "-b:a", "192k"]
    if low.endswith((".jpg", ".jpeg", ".png")):
        return ["-frames:v", "1"]
    return V_OUT + A_OUT


def want_audio(meta):
    """الناتج لازم يبقى صوت لو الملف مفيهوش صورة."""
    return not meta["has_video"]


def join_audio(files, out):
    """دمج صوت: بناخد الصوت من أي ملف (فيديو أو صوت) ونلزقه ورا بعضه."""
    if len(files) < 2:
        raise MontageError("محتاج ملفين على الأقل")
    metas = [info(f) for f in files]
    if not any(m["has_audio"] for m in metas):
        raise MontageError("مفيش صوت في الملفات دي")
    args = [FFMPEG, "-y"]
    for f in files:
        args += ["-i", f]
    chains, labels = [], []
    for i, m in enumerate(metas):
        if m["has_audio"]:
            chains.append("[%d:a]aresample=44100,aformat=sample_fmts=fltp:"
                          "channel_layouts=stereo[a%d]" % (i, i))
        else:
            dur = m["duration"] or 0.5
            chains.append("anullsrc=r=44100:cl=stereo:d=%.3f[a%d]" % (dur, i))
        labels.append("[a%d]" % i)
    graph = ";".join(chains) + ";" + "".join(labels) + \
        "concat=n=%d:v=0:a=1[ao]" % len(files)
    run(args + ["-filter_complex", graph, "-map", "[ao]",
                "-c:a", "libmp3lame", "-b:a", "192k", out])
    return out


def mute(src, out):
    """كتم الصوت: فيديو من غير صوت."""
    m = info(src)
    if not m["has_video"]:
        raise MontageError("الملف ده صوت، مفيش صورة أكتمها")
    run([FFMPEG, "-y", "-i", src, "-map", "0:v:0", "-an", "-c:v", "copy", out])
    return out


def loudness(src, out, lufs=-14.0):
    """ضبط مستوى الصوت على مستوى يوتيوب (-14 LUFS) من غير ما يعلّي في الصفير."""
    m = info(src)
    if not m["has_audio"]:
        raise MontageError("الملف ده مفيهوش صوت")
    af = "loudnorm=I=%.1f:TP=-1.5:LRA=11" % lufs
    if m["has_video"]:
        args = [FFMPEG, "-y", "-i", src, "-map", "0:v:0", "-map", "0:a:0",
                "-c:v", "copy", "-af", af, "-c:a", "aac", "-b:a", "192k", out]
    else:
        args = [FFMPEG, "-y", "-i", src, "-vn", "-af", af,
                "-c:a", "libmp3lame", "-b:a", "192k", out]
    run(args)
    return out


def frame_at(src, t, out):
    """صورة من الفيديو عند ثانية معينة."""
    m = info(src)
    if not m["has_video"]:
        raise MontageError("الملف ده صوت، مفيش صورة أطلعها")
    t = max(0.0, min(float(t), max(0.0, (m["duration"] or 1) - 0.05)))
    run([FFMPEG, "-y", "-ss", "%.3f" % t, "-i", src, "-frames:v", "1",
         "-q:v", "2", out])
    return out


def resize(src, out, height=1080):
    """تصغير/تكبير لأرتفاع معيّن مع الحفاظ على النسبة."""
    m = info(src)
    if not m["has_video"]:
        raise MontageError("الملف ده صوت، مفيش صورة أغير مقاسها")
    h = int(height) - (int(height) % 2)
    vf = "scale=-2:%d,setsar=1" % h
    run([FFMPEG, "-y", "-i", src, "-vf", vf, "-map", "0:v:0", "-map", "0:a:0?"]
        + V_OUT + A_OUT + [out])
    return out


def rotate(src, out, degrees=90):
    """تدوير الصورة 90/180/270 درجة."""
    m = info(src)
    if not m["has_video"]:
        raise MontageError("الملف ده صوت، مفيش صورة أدوّرها")
    deg = int(degrees) % 360
    if deg not in (90, 180, 270):
        raise MontageError("التدوير 90 أو 180 أو 270 بس")
    if deg == 90:
        vf = "transpose=1"
    elif deg == 270:
        vf = "transpose=2"
    else:
        vf = "hflip,vflip"
    run([FFMPEG, "-y", "-i", src, "-vf", vf + ",setsar=1",
         "-map", "0:v:0", "-map", "0:a:0?"] + V_OUT + A_OUT + [out])
    return out


def image_audio(image, audio, out, zoom=True):
    """صورة ثابتة + صوت = فيديو، بزووم هادي عشان الصورة تبقى حيّة."""
    am = info(audio)
    if not am["has_audio"]:
        raise MontageError("الملف التاني مفيهوش صوت")
    dur = am["duration"]
    if dur <= 0:
        raise MontageError("مش قادر أقرا مدة الصوت")
    w, h = 1080, 1920
    if zoom:
        vf = ("scale=%d:%d:force_original_aspect_ratio=increase,crop=%d:%d,"
              "zoompan=z='min(1.0+0.0004*on,1.12)':d=1:x='iw/2-(iw/zoom/2)':"
              "y='ih/2-(ih/zoom/2)':s=%dx%d:fps=30,setsar=1,format=yuv420p"
              % (w, h, w, h, w, h))
    else:
        vf = ("scale=%d:%d:force_original_aspect_ratio=decrease,"
              "pad=%d:%d:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1,format=yuv420p"
              % (w, h, w, h))
    args = [FFMPEG, "-y", "-loop", "1", "-i", image, "-i", audio,
            "-vf", vf, "-map", "0:v:0", "-map", "1:a:0",
            "-t", "%.3f" % dur, "-c:v", "libx264", "-preset", "veryfast",
            "-crf", "23", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "160k",
            "-shortest", "-movflags", "+faststart", out]
    run(args)
    return out


def compress_audio(src, target_mb, out):
    """ضغط ملف صوت لحجم معيّن."""
    m = info(src)
    dur = m["duration"]
    if dur <= 0:
        raise MontageError("مش قادر أقرا مدة الملف")
    if not m["has_audio"]:
        raise MontageError("الملف ده مفيهوش صوت")
    kbps = int((target_mb * 1024 * 1024 * 8 / dur) / 1000 * 0.95)
    kbps = max(32, min(320, kbps))
    run([FFMPEG, "-y", "-i", src, "-vn", "-c:a", "libmp3lame",
         "-b:a", "%dk" % kbps, out])
    return out
