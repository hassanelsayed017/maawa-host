"""ffmpeg operations behind the montage bot."""
import json
import math
import os
import re
import shutil
import subprocess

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


V_OUT = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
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
            "-map", "0:v:0?", "-map", "0:a:0?"] + V_OUT + A_OUT + [out]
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
    if base is None:
        raise MontageError("مفيش فيديو في الملفات")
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
    if not vm["has_video"]:
        raise MontageError("الملف الأول مفيهوش فيديو")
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
