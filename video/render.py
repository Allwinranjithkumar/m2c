"""Render the m2c walkthrough video from build/shots and script.py.

    python render.py [--ffmpeg PATH] [--voice "Microsoft Zira Desktop"] [--preview SCENE_INDEX]

Steps: synthesise each caption line with Windows speech (System.Speech, offline), lay the lines out on a
timeline, mix one voice track, draw every frame with Pillow in the Electric Cobalt Blue / Vibrant Neon
Yellow palette with the captions burned in, and encode H.264 + AAC with ffmpeg. Also writes an .srt
caption file next to the MP4.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import subprocess
import sys
import wave
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from script import RESULTS, SCENES

HERE = Path(__file__).resolve().parent
BUILD = HERE / "build"
SHOTS = BUILD / "shots"
VOICE = BUILD / "voice"
OUT = HERE / "m2c_walkthrough.mp4"
SRT = HERE / "m2c_walkthrough.srt"

W, H, FPS = 1920, 1080, 25
RATE = 22050

# palette (from the reference swatches)
BLUE = (0x08, 0x64, 0xE8)      # Electric Cobalt Blue #0864E8
YELLOW = (0xF5, 0xFF, 0x00)    # Vibrant Neon Yellow #F5FF00
INK = (0x06, 0x1A, 0x40)       # dark navy for text on yellow
WHITE = (255, 255, 255)
SOFT = (0xC9, 0xDD, 0xFF)      # light blue for secondary text on cobalt

FONTS = HERE.parent / "frontend" / "node_modules" / "@fontsource"


def font(weight: int, size: int, mono: bool = False):
    fam = "ibm-plex-mono" if mono else "ibm-plex-sans"
    return ImageFont.truetype(str(FONTS / fam / "files" / f"{fam}-latin-{weight}-normal.woff"), size)


F_TITLE = font(600, 46)
F_ROUTE = font(400, 24, mono=True)
F_BRAND = font(500, 24)
F_CAP = font(500, 34)
F_CARD_BIG = font(700, 150)
F_CARD_SUB = font(500, 46)
F_CARD_TXT = font(400, 32)
F_TABLE = font(400, 32)
F_TABLE_B = font(600, 32)

# layout
PAD = 80
PANEL = (PAD, 120, W - PAD, 880)        # screenshot window
PW, PH = PANEL[2] - PANEL[0], PANEL[3] - PANEL[1]
CAP = (PAD, 912, W - PAD, 1040)          # caption band
FADE = 0.4                               # seconds of cross-fade between beats
LEAD, GAP, TAIL = 0.45, 0.30, 0.55       # silence before, between and after lines


# ----------------------------------------------------------------------------- speech
def synthesise(lines: list[str], voice: str) -> dict[str, Path]:
    VOICE.mkdir(parents=True, exist_ok=True)
    out, todo = {}, []
    for t in lines:
        h = hashlib.sha1(f"{voice}|{t}".encode()).hexdigest()[:16]
        p = VOICE / f"{h}.wav"
        out[t] = p
        if not p.exists():
            todo.append({"text": t, "path": str(p)})
    if todo:
        job = BUILD / "tts_job.json"
        job.write_text(json.dumps(todo), encoding="utf-8")
        ps = f"""
Add-Type -AssemblyName System.Speech
$s = New-Object System.Speech.Synthesis.SpeechSynthesizer
$s.SelectVoice('{voice}')
$s.Rate = 0
$fmt = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo({RATE}, [System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen, [System.Speech.AudioFormat.AudioChannel]::Mono)
foreach ($j in (Get-Content -Raw -Encoding UTF8 '{job}' | ConvertFrom-Json)) {{
  $s.SetOutputToWaveFile($j.path, $fmt)
  $s.Speak($j.text)
}}
$s.SetOutputToNull()
"""
        subprocess.run(["powershell", "-NoProfile", "-Command", ps], check=True)
        print(f"synthesised {len(todo)} line(s)")
    return out


def read_wav(p: Path) -> np.ndarray:
    with wave.open(str(p)) as w:
        assert w.getframerate() == RATE and w.getsampwidth() == 2 and w.getnchannels() == 1
        a = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
    # trim leading/trailing near-silence so the timing follows the words
    nz = np.flatnonzero(np.abs(a) > 300)
    return a[max(0, nz[0] - 400): nz[-1] + 1200] if nz.size else a


# ----------------------------------------------------------------------------- timeline
def build_timeline(voice: str):
    all_lines = [l for sc in SCENES for l in (sc.get("lines") or [l for b in sc["beats"] for l in b["lines"]])]
    wavs = synthesise(all_lines, voice)
    audio = {t: read_wav(p) for t, p in wavs.items()}
    beats, caps, t = [], [], 0.0
    for si, sc in enumerate(SCENES):
        units = [{"card": sc["card"], "lines": sc["lines"]}] if "card" in sc else sc["beats"]
        for b in units:
            start = t
            t += LEAD
            for line in b["lines"]:
                d = len(audio[line]) / RATE
                caps.append({"start": t, "end": t + d, "text": line, "audio": audio[line]})
                t += d + GAP
            t += TAIL - GAP
            beats.append({**b, "scene": si, "title": sc.get("title"), "route": sc.get("route"), "start": start, "end": t})
    return beats, caps, t


def mix(caps, total) -> np.ndarray:
    track = np.zeros(int(math.ceil(total * RATE)) + RATE, dtype=np.int32)
    for c in caps:
        i = int(c["start"] * RATE)
        track[i:i + len(c["audio"])] += c["audio"]
    return np.clip(track, -32768, 32767).astype(np.int16)


def write_wav(p: Path, a: np.ndarray):
    with wave.open(str(p), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(a.tobytes())


def write_srt(caps):
    def ts(x):
        ms = int(round(x * 1000))
        return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"
    SRT.write_text("".join(f"{i}\n{ts(c['start'])} --> {ts(c['end'])}\n{c['text']}\n\n" for i, c in enumerate(caps, 1)), encoding="utf-8")


# ----------------------------------------------------------------------------- drawing
def wrap(draw, text, f, width):
    words, lines, cur = text.split(), [], ""
    for w_ in words:
        nxt = f"{cur} {w_}".strip()
        if draw.textlength(nxt, font=f) <= width or not cur:
            cur = nxt
        else:
            lines.append(cur)
            cur = w_
    return lines + [cur] if cur else lines


def caption_layer(img, text, on_card=False):
    d = ImageDraw.Draw(img)
    bg, fg = (BLUE, WHITE) if on_card else (YELLOW, INK)
    d.rounded_rectangle(CAP, radius=4, fill=bg)
    if not text:
        return
    lines = wrap(d, text, F_CAP, CAP[2] - CAP[0] - 80)[:3]
    lh = 44
    y = (CAP[1] + CAP[3]) / 2 - lh * len(lines) / 2
    for ln in lines:
        d.text(((CAP[0] + CAP[2]) / 2, y + lh / 2), ln, font=F_CAP, fill=fg, anchor="mm")
        y += lh


_shots: dict[str, Image.Image] = {}


def shot(name):
    if name not in _shots:
        _shots[name] = Image.open(SHOTS / f"{name}.png").convert("RGB")
    return _shots[name]


def ease(x):
    x = min(1.0, max(0.0, x))
    return x * x * (3 - 2 * x)


def view_box(b, u):
    """Source rectangle (x, y, w, h) shown at progress u (0..1) of beat b."""
    img = shot(b["shot"])
    iw, ih = img.size
    if "box" in b:
        x0, y0, w0 = b["box"]
        x1, y1, w1 = b.get("box2", b["box"])
        k = ease((u - 0.12) / 0.6)
        x, y, w = x0 + (x1 - x0) * k, y0 + (y1 - y0) * k, w0 + (w1 - w0) * k
    else:
        w, x = iw, 0
        s0, s1 = b.get("scroll", (0, 0))
        span = max(0.0, ih - iw * PH / PW)
        y = span * (s0 + (s1 - s0) * ease((u - 0.1) / 0.8))
    h = w * PH / PW
    y = min(max(0, y), max(0, ih - h))
    return x, y, w, h


def page_frame(b, u, text):
    img = Image.new("RGB", (W, H), BLUE)
    d = ImageDraw.Draw(img)
    d.text((PAD, 62), b["title"], font=F_TITLE, fill=WHITE, anchor="ls")
    d.text((PAD + d.textlength(b["title"], font=F_TITLE) + 28, 60), b["route"], font=F_ROUTE, fill=SOFT, anchor="ls")
    d.text((W - PAD, 60), "m2c  MATLAB to embedded C", font=F_BRAND, fill=YELLOW, anchor="rs")
    x, y, w, h = view_box(b, u)
    src = shot(b["shot"])
    crop = src.crop((int(x), int(y), int(x + w), int(min(src.size[1], y + h))))
    ch = round(crop.size[1] * PW / crop.size[0])
    crop = crop.resize((PW, min(PH, ch)), Image.BILINEAR)
    panel = Image.new("RGB", (PW, PH), WHITE)
    panel.paste(crop, (0, 0))
    d.rounded_rectangle((PANEL[0] - 4, PANEL[1] - 4, PANEL[2] + 3, PANEL[3] + 3), radius=4, fill=YELLOW)
    img.paste(panel, PANEL[:2])
    caption_layer(img, text)
    return img


def intro_frame(text):
    img = Image.new("RGB", (W, H), YELLOW)
    d = ImageDraw.Draw(img)
    d.text((PAD + 40, 420), "m2c", font=F_CARD_BIG, fill=BLUE, anchor="ls")
    d.text((PAD + 48, 510), "MATLAB algorithms to portable embedded C,", font=F_CARD_SUB, fill=INK, anchor="ls")
    d.text((PAD + 48, 570), "checked against MATLAB itself.", font=F_CARD_SUB, fill=INK, anchor="ls")
    d.rectangle((PAD + 48, 620, PAD + 168, 626), fill=BLUE)
    d.text((PAD + 48, 690), "A walkthrough of every page, with the bundled 15-tap FIR filter.", font=F_CARD_TXT, fill=INK, anchor="ls")
    caption_layer(img, text, on_card=True)
    return img


def results_frame(text):
    img = Image.new("RGB", (W, H), BLUE)
    d = ImageDraw.Draw(img)
    d.text((PAD, 110), "Bundled examples, validated against MATLAB R2023a", font=F_TITLE, fill=WHITE, anchor="ls")
    d.text((PAD, 162), "From docs/examples/RESULTS.md. Every row was measured in one run.", font=F_CARD_TXT, fill=SOFT, anchor="ls")
    x0, x1, x2, x3 = PAD, PAD + 640, PAD + 1080, W - PAD
    y = 225
    d.rectangle((x0, y - 46, x3, y + 14), fill=YELLOW)
    for x, t in ((x0 + 20, "Example"), (x1, "Validation"), (x2, "Passed / cases")):
        d.text((x, y), t, font=F_TABLE_B, fill=INK, anchor="ls")
    y += 70
    for name, status, n in RESULTS:
        col = YELLOW if status == "validated" else WHITE
        d.text((x0 + 20, y), name, font=F_TABLE, fill=WHITE, anchor="ls")
        d.text((x1, y), status, font=F_TABLE_B, fill=col, anchor="ls")
        d.text((x2, y), n, font=F_TABLE, fill=WHITE, anchor="ls")
        d.line((x0, y + 22, x3, y + 22), fill=(0x3A, 0x84, 0xEE), width=2)
        y += 72
    caption_layer(img, text)
    return img


def frame_at(beats, caps, t):
    bi = next((i for i, b in enumerate(beats) if b["start"] <= t < b["end"]), len(beats) - 1)
    b = beats[bi]
    text = next((c["text"] for c in caps if c["start"] - 0.15 <= t < c["end"] + GAP), "")

    def render(bb, tt, txt):
        u = (tt - bb["start"]) / max(1e-6, bb["end"] - bb["start"])
        if bb.get("card") == "intro":
            return intro_frame(txt)
        if bb.get("card") == "results":
            return results_frame(txt)
        return page_frame(bb, u, txt)

    img = render(b, t, text)
    # cross-fade from the previous beat at the start of a beat
    if bi > 0 and t - b["start"] < FADE:
        prev = render(beats[bi - 1], beats[bi - 1]["end"] - 1e-3, "")
        a = (t - b["start"]) / FADE
        img = Image.blend(prev, img, ease(a))
    # fade from and to black at the ends
    total = beats[-1]["end"]
    k = min(1.0, t / 0.6, (total - t) / 0.8)
    if k < 1:
        img = Image.blend(Image.new("RGB", (W, H), (0, 0, 0)), img, max(0.0, k))
    return img


# ----------------------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ffmpeg", default=os.environ.get("FFMPEG", "ffmpeg"))
    ap.add_argument("--voice", default="Microsoft Zira Desktop")
    ap.add_argument("--stills", action="store_true", help="only write one still per beat to build/stills")
    a = ap.parse_args()

    beats, caps, total = build_timeline(a.voice)
    print(f"{len(beats)} beats, {len(caps)} captions, {total:.1f} s")
    if a.stills:
        st = BUILD / "stills"
        st.mkdir(exist_ok=True)
        for i, b in enumerate(beats):
            c = next((c for c in caps if c["start"] >= b["start"]), None)
            frame_at(beats, caps, (c["start"] + 0.2) if c else b["start"] + 0.5).save(st / f"{i:02d}.png")
        print("stills written")
        return

    wav = BUILD / "voice.wav"
    write_wav(wav, mix(caps, total))
    write_srt(caps)
    cmd = [a.ffmpeg, "-y", "-loglevel", "error",
           "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-",
           "-i", str(wav),
           "-map", "0:v", "-map", "1:a",
           "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-pix_fmt", "yuv420p",
           "-c:a", "libvo_aacenc", "-b:a", "128k", "-ar", "44100",
           "-movflags", "+faststart", "-t", f"{total:.2f}", str(OUT)]
    p = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    n = int(total * FPS)
    last_key, last = None, None
    for i in range(n):
        t = i / FPS
        img = frame_at(beats, caps, t)
        p.stdin.write(img.tobytes())
        if i % (FPS * 10) == 0:
            print(f"  {t:6.1f} / {total:.1f} s", flush=True)
    p.stdin.close()
    if p.wait() != 0:
        sys.exit("ffmpeg failed")
    print("wrote", OUT, "and", SRT)


if __name__ == "__main__":
    main()
