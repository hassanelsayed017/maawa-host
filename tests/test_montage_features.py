#!/usr/bin/env python3
"""اختبار ميزات مونتاج الثلاثة: كشف التكرار، صوت في الآخر، ترجمة محروقة.

بيشتغل على ملفات حقيقية بيبنيها بنفسه (صوت فيه نغمات متغيّرة + فيديو testsrc2)،
وبيتأكد من الأرقام: مكان التكرار اللي اتشال، مستوى الصوت بعد اللزق،
وإن الترجمة ظاهرة في وقتها ومش ظاهرة براه.

    python3 tests/test_montage_features.py
"""
from __future__ import annotations

import math
import os
import random
import struct
import subprocess
import sys
import tempfile
import wave

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "bots", "montage"))

import montage as M  # noqa: E402

RESULTS = []
RATE = 44100


def check(name, ok, detail=""):
    RESULTS.append((name, bool(ok), detail))
    print(("PASS  " if ok else "FAIL  ") + name + ("" if ok else "   [%s]" % detail),
          flush=True)
    return bool(ok)


def ff(args):
    subprocess.run([M.FFMPEG, "-y", "-v", "error"] + args, check=True)


def melody(seconds, seed=7):
    """نغمات بأطوال وترددات وقويات مختلفة — زي كلام/تلاوة، مش نغمة واحدة."""
    rnd = random.Random(seed)
    out = []
    total = int(seconds * RATE)
    while len(out) < total:
        dur = rnd.choice([0.35, 0.45, 0.6, 0.8, 1.1])
        f0 = rnd.choice([180, 205, 220, 260, 290, 330, 392, 440])
        amp = rnd.choice([0.35, 0.5, 0.65, 0.8])
        gains = [rnd.uniform(0.35, 1.0) for _ in range(6)]
        n = int(dur * RATE)
        for i in range(n):
            env = min(1.0, i / (0.02 * RATE)) * math.exp(-2.2 * i / n)
            v = 0.0
            for h in range(1, 7):
                v += gains[h - 1] * 0.55 ** (h - 1) * math.sin(2 * math.pi * f0 * h * i / RATE)
            v *= amp * env / 2.2
            v += rnd.uniform(-0.01, 0.01)
            out.append(v)
    return out[:total]


def write_wav(path, samples, rate=RATE):
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"".join(
            struct.pack("<h", max(-32000, min(32000, int(s * 32000)))) for s in samples))


def pcm(path, rate=8000):
    raw = M._pcm_mono(path, rate=rate)
    x = M._pcm_array(raw)
    return x, rate


def load_pcm(path):
    return M._pcm_array(M._pcm_mono(path))


def sim_arr(a, pa, b, pb, win=1600):
    if pa < 0 or pb < 0 or pa + win > len(a) or pb + win > len(b):
        return 0.0
    num = d1 = d2 = 0.0
    for t in range(win):
        u, v = a[pa + t], b[pb + t]
        num += u * v
        d1 += u * u
        d2 += v * v
    if d1 <= 0 or d2 <= 0:
        return 0.0
    return num / math.sqrt(d1 * d2)


def best_shift(cut_path, t_out, ref_path, lo, hi, win=1600):
    """أفضل تطابق للصوت بعد وقت معيّن، وإزاحته."""
    a = load_pcm(cut_path)
    b = load_pcm(ref_path)
    best = (0.0, 0.0)
    t = lo
    while t <= hi:
        v = sim_arr(a, int(t_out * 8000), b, int(t * 8000), win)
        if v > best[0]:
            best = (v, t)
        t += 0.01
    return best


def gray_frame(path, t, w=320, h=180):
    p = subprocess.run([M.FFMPEG, "-v", "error", "-ss", "%.3f" % t, "-i", path,
                        "-frames:v", "1", "-vf", "scale=%d:%d" % (w, h),
                        "-f", "rawvideo", "-pix_fmt", "gray", "-"],
                       capture_output=True)
    return p.stdout[: w * h]


def diff_band(a, b, w=320, h=180, top=0.55):
    """متوسط الفرق في الشريط اللي تحت (مكان الترجمة)."""
    y0 = int(h * top)
    tot = n = 0
    for y in range(y0, h):
        row = y * w
        for x in range(w):
            tot += abs(a[row + x] - b[row + x])
            n += 1
    return tot / max(1, n)


def changed_pixels(a, b, w=320, h=180, top=0.5, thr=60):
    """عدد البكسلات اللي اتغيرت بشكل واضح في النص التحتاني."""
    y0 = int(h * top)
    n = 0
    for y in range(y0, h):
        row = y * w
        for x in range(w):
            if abs(a[row + x] - b[row + x]) >= thr:
                n += 1
    return n


# ------------------------------------------------------------------ التكرار
def test_duplicate(tmp):
    base = melody(20.0)
    write_wav(os.path.join(tmp, "base.wav"), base)
    write_wav(os.path.join(tmp, "dup.wav"),
              base[: 12 * RATE] + base[4 * RATE:7 * RATE] + base[15 * RATE:])
    dup = os.path.join(tmp, "dup.mp4")
    ff(["-i", os.path.join(tmp, "dup.wav"),
        "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=25:duration=20",
        "-map", "1:v", "-map", "0:a", "-c:v", "libx264", "-preset", "veryfast",
        "-crf", "23", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "160k", dup])

    found = M.find_repeat(dup)
    ok = check("كشف التكرار: لقى المقطع", bool(found), "find_repeat رجّع None")
    if not found:
        return
    print("   المقطع المتكرر: من %.2f لـ %.2f، النسخة التانية عند %.2f، الطول %.2f، الفرق %.2f ثانية"
          % (found["start1"], found["start1"] + found["length"],
             found["start2"], found["length"], found["lag"]))
    check("كشف التكرار: مكان النسخة التانية (12.00)", abs(found["start2"] - 12.0) <= 0.15,
          "%.2f" % found["start2"])
    check("كشف التكرار: طول المقطع (3.00)", abs(found["length"] - 3.0) <= 0.3,
          "%.2f" % found["length"])
    check("كشف التكرار: الفرق بين النسختين (8.00)", abs(found["lag"] - 8.0) <= 0.15,
          "%.2f" % found["lag"])
    check("كشف التكرار: تأكيد على مستوى العينة", found["wave_score"] >= 0.95,
          "%.3f" % found["wave_score"])

    out = M.cut_repeat(dup, found["start2"], found["length"],
                       os.path.join(tmp, "cut.mp4"))
    dur_in, dur_out = M.info(dup)["duration"], M.info(out)["duration"]
    shift = dur_in - dur_out                    # اللي اتشال فعليًا (بما فيه الكرّس فيد)
    print("   المدة: %.2f -> %.2f (اتشال %.2f، منها كرّس فيد 0.2)" % (dur_in, dur_out, shift))
    check("القص: المدة نقصت قد المقطع", abs(shift - found["length"]) <= 0.35,
          "%.2f" % shift)

    ref = os.path.join(tmp, "base.wav")
    cut_arr, base_arr = load_pcm(out), load_pcm(ref)
    before = sim_arr(cut_arr, int(6.0 * 8000), base_arr, int(6.0 * 8000))
    before2 = sim_arr(cut_arr, int(11.5 * 8000), base_arr, int(11.5 * 8000))
    check("القص: الصوت قبل الوصلة زي الأصل", min(before, before2) >= 0.85,
          "%.3f/%.3f" % (before, before2))

    # بعد الوصلة: الصوت رجع للأصل، والإزاحة = الطول + الكرّس فيد
    v, t_best = best_shift(out, 13.0, ref,
                           13.0 + found["length"] + 0.02,
                           13.0 + found["length"] + 0.45)
    shift_audio = t_best - 13.0
    print("   الصوت بعد الوصلة: تطابق %.3f مع الأصل عند %.2f ثانية (إزاحة %.2f، المتوقع %.2f)"
          % (v, t_best, shift_audio, found["length"] + 0.2))
    check("القص: الصوت بعد الوصلة رجع للأصل من غير التكرار", v >= 0.95, "%.3f" % v)
    check("القص: الإزاحة = طول المقطع + الكرّس فيد",
          abs(shift_audio - (found["length"] + 0.2)) <= 0.06, "%.2f" % shift_audio)

    # الصورة ماشية مع الصوت: نفس لحظة المصدر (مفيش انحراف بينهم)
    for t in (13.0, 16.0):
        f_out = gray_frame(out, t)
        f_ref = gray_frame(dup, t + shift_audio)
        d = diff_band(f_out, f_ref, top=0.0) if (f_out and f_ref) else 999
        check("القص: الصورة عند %.1f ثانية هي نفس لحظة الصوت (مفيش انحراف)" % t, d < 4.0,
              "%.2f" % d)


def test_no_duplicate(tmp):
    base = melody(14.0, seed=11)
    write_wav(os.path.join(tmp, "plain.wav"), base)
    plain = os.path.join(tmp, "plain.mp4")
    ff(["-i", os.path.join(tmp, "plain.wav"),
        "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=25:duration=14",
        "-map", "1:v", "-map", "0:a", "-c:v", "libx264", "-preset", "veryfast",
        "-crf", "23", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "160k", plain])
    check("كشف التكرار: ملف مفيهوش تكرار -> مفيش إنذار كاذب",
          M.find_repeat(plain) is None, "لقى تكرار في ملف سليم")


# --------------------------------------------------------- صوت في الآخر
def test_append(tmp):
    video = os.path.join(tmp, "tail_in.mp4")
    clip = os.path.join(tmp, "tail_clip.mp3")
    ff(["-f", "lavfi", "-i", "testsrc2=size=640x360:rate=25:duration=10",
        "-f", "lavfi", "-i", "sine=frequency=440:duration=10:sample_rate=44100",
        "-map", "0:v", "-map", "1:a", "-c:v", "libx264", "-preset", "veryfast",
        "-crf", "23", "-pix_fmt", "yuv420p", "-af", "volume=-20dB",
        "-c:a", "aac", "-b:a", "160k", video])
    ff(["-f", "lavfi", "-i", "sine=frequency=660:duration=6.7:sample_rate=44100",
        "-af", "volume=-27dB", "-c:a", "libmp3lame", "-b:a", "192k", clip])

    base_db, _ = M.mean_db(video)
    clip_db, _ = M.mean_db(clip)
    print("   مستوى الفيديو %.1f dB، مستوى المقطع %.1f dB" % (base_db, clip_db))

    stats = {}
    out = M.append_audio(video, clip, os.path.join(tmp, "tail_out.mp4"), stats=stats)
    info = M.info(out)
    print("   المدة: %.2f (المتوقع 17.20)، الزيادة %.1f dB" % (info["duration"], stats["gain_db"]))
    check("صوت في الآخر: المدة = فيديو + سكتة + مقطع",
          abs(info["duration"] - 17.2) <= 0.25, "%.2f" % info["duration"])

    tail_db, tail_max = M.mean_db(out, start=10.8, end=17.0)
    head_db, _ = M.mean_db(out, start=0.2, end=9.8)
    gap_db, _ = M.mean_db(out, start=10.05, end=10.45)
    print("   المستويات بعد اللزق: الأول %.1f، السكتة %.1f، المقطع %.1f dB (أقصى %.1f)"
          % (head_db, gap_db, tail_db, tail_max))
    check("صوت في الآخر: المقطع مسموع ومستواه زي الفيديو",
          tail_db is not None and abs(tail_db - base_db) <= 1.5,
          "المقطع %.1f والمفروض %.1f" % (tail_db or -999, base_db))
    check("صوت في الآخر: فيه سكتة قصيرة قبل المقطع",
          gap_db is not None and gap_db < -45, "%.1f dB" % (gap_db or 0))
    check("صوت في الآخر: الصوت القديم ما اتغيرش", abs(head_db - base_db) <= 1.0,
          "%.1f مقابل %.1f" % (head_db, base_db))
    check("صوت في الآخر: مفيش قص (clipping)", tail_max is not None and tail_max <= -0.2,
          "أقصى %.1f dB" % (tail_max or 0))

    # الصورة ماشية لآخر الفيديو، مش واقفة قبل الصوت
    last = gray_frame(out, 17.0)
    check("صوت في الآخر: الصورة لسه موجودة في آخر ثانية", len(last) > 0, "مفيش فريم")


# ------------------------------------------------------- ترجمة على الفيديو
SRT = """1
00:00:00,500 --> 00:00:02,500
بسم الله الرحمن الرحيم

2
00:00:04,000 --> 00:00:06,000
صدق الله العظيم
"""


def test_subtitles(tmp):
    video = os.path.join(tmp, "subs_in.mp4")
    ff(["-f", "lavfi", "-i", "testsrc2=size=640x360:rate=25:duration=8",
        "-f", "lavfi", "-i", "sine=frequency=300:duration=8:sample_rate=44100",
        "-map", "0:v", "-map", "1:a", "-c:v", "libx264", "-preset", "veryfast",
        "-crf", "23", "-pix_fmt", "yuv420p", "-af", "volume=-20dB",
        "-c:a", "aac", "-b:a", "160k", video])
    srt = os.path.join(tmp, "subs.srt")
    with open(srt, "w", encoding="utf-8") as f:
        f.write(SRT)
    check("الترجمة: قرا عدد الأسطر", M.subtitle_cues(srt) == 2,
          str(M.subtitle_cues(srt)))

    out = M.burn_subs(video, srt, os.path.join(tmp, "subs_out.mp4"))
    info = M.info(out)
    check("الترجمة: المدة ما اتغيرتش", abs(info["duration"] - 8.0) <= 0.25,
          "%.2f" % info["duration"])
    check("الترجمة: الصوت لسه موجود", info["has_audio"], "مفيش صوت")

    inside1 = changed_pixels(gray_frame(out, 1.5), gray_frame(video, 1.5))
    inside2 = changed_pixels(gray_frame(out, 5.0), gray_frame(video, 5.0))
    outside1 = changed_pixels(gray_frame(out, 3.0), gray_frame(video, 3.0))
    outside2 = changed_pixels(gray_frame(out, 7.0), gray_frame(video, 7.0))
    print("   بكسلات اتغيرت تحت: جوه الترجمة %d/%d، برّاها %d/%d"
          % (inside1, inside2, outside1, outside2))
    check("الترجمة: النص ظاهر في وقته (0:01.5 و 0:05.0)",
          min(inside1, inside2) > 150, "%d بكسل" % min(inside1, inside2))
    check("الترجمة: مفيش نص برّه وقته (0:03.0 و 0:07.0)",
          max(outside1, outside2) < 30, "%d بكسل" % max(outside1, outside2))

    png = os.path.join(tmp, "subs_frame.png")
    subprocess.run([M.FFMPEG, "-y", "-v", "error", "-ss", "1.5", "-i", out,
                    "-frames:v", "1", png], check=True)
    print("   فريم للعين: " + png)


def test_duplicate_vfr(tmp):
    """نفس القص لكن على فيديو معدل إطاراته مش ثابت (زي تصوير الموبايل).

    ده اللي وقع على السيرفر: المقاطع المقصوصة بتفقد معدل الإطارات فـ xfade بيرفضها
    ("inputs needs to be a constant frame rate; current rate of 1/0 is invalid").
    """
    base = melody(20.0, seed=5)
    write_wav(os.path.join(tmp, "vfrbase.wav"), base)
    write_wav(os.path.join(tmp, "vfrdup.wav"),
              base[:12 * RATE] + base[4 * RATE:7 * RATE] + base[15 * RATE:])
    src = os.path.join(tmp, "vfr.mp4")
    ff(["-i", os.path.join(tmp, "vfrdup.wav"),
        "-f", "lavfi", "-i", "testsrc2=size=320x240:rate=30:duration=20",
        "-map", "1:v", "-map", "0:a",
        "-vf", "setpts='(N/30+0.012*mod(N\\,5))/TB'", "-fps_mode", "passthrough",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "30",
        "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "96k", "-shortest", src])

    found = M.find_repeat(src)
    if not check("معدل غير ثابت: لقى التكرار", bool(found), "find_repeat رجّع None"):
        return
    print("   الفرق %.2f ثانية، الطول %.2f، النسخة التانية عند %.2f"
          % (found["lag"], found["length"], found["start2"]))

    out = M.cut_repeat(src, found["start2"], found["length"],
                       os.path.join(tmp, "vfr_cut.mp4"))
    info = M.out_info = M.info(out)
    dur_in = M.info(src)["duration"]
    removed = dur_in - info["duration"]
    print("   المدة: %.2f -> %.2f (اتشال %.2f)" % (dur_in, info["duration"], removed))
    check("معدل غير ثابت: القص اشتغل والمدة صح",
          abs(removed - (found["length"] + 0.2)) <= 0.35, "%.2f" % removed)
    check("معدل غير ثابت: الناتج فيه صورة وصوت",
          info["has_video"] and info["has_audio"], str(info)[:60])

    # معدل الإطارات لازم يبقى ثابت ورقم معقول، مش 1/0 ولا 1585/59
    stream = next((x for x in M.probe(out).get("streams", [])
                   if x.get("codec_type") == "video"), {})
    afr = str(stream.get("avg_frame_rate") or "0/0")
    num, _, den = afr.partition("/")
    ok_fps = den == "1" and 5 <= float(num or 0) <= 120
    print("   معدل الإطارات في الناتج: %s" % afr)
    check("معدل غير ثابت: الناتج بمعدل إطارات ثابت", ok_fps, afr)

    # ملف سليم يتقري من أوله لآخره من غير أي خطأ
    p = subprocess.run([M.FFMPEG, "-v", "error", "-i", out, "-f", "null", "-"],
                       capture_output=True, text=True)
    check("معدل غير ثابت: الملف بيتفك بالكامل من غير أخطاء",
          p.returncode == 0 and not (p.stderr or "").strip(),
          "rc=%d %s" % (p.returncode, (p.stderr or "")[:120]))


def main():
    tmp = tempfile.mkdtemp(prefix="montage-test-")
    print("مجلد الاختبار: " + tmp)
    print("ffmpeg: " + M.FFMPEG)
    test_duplicate(tmp)
    test_no_duplicate(tmp)
    test_duplicate_vfr(tmp)
    test_append(tmp)
    test_subtitles(tmp)
    bad = [r for r in RESULTS if not r[1]]
    print("\n%d اختبار، %d نجحوا، %d فشلوا" % (len(RESULTS), len(RESULTS) - len(bad), len(bad)))
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
