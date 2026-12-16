#!/usr/bin/env python3
"""Silero v5 TTS для Termux: один голос, чистый текст, опционально play/save."""
import argparse
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import urllib.request
import wave

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import numpy as np
import tts_book as tb

SPEAKERS = ["aidar", "baya", "kseniya", "xenia", "eugene"]


def notify(msg):
    if shutil.which("termux-toast"):
        try:
            subprocess.run(["termux-toast", "-s", msg], check=False,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
        except Exception:
            pass


def read_text(args):
    if args.clipboard:
        if not shutil.which("termux-clipboard-get"):
            sys.exit("нет termux-clipboard-get: установи Termux:API")
        r = subprocess.run(["termux-clipboard-get"], capture_output=True, text=True)
        if r.returncode != 0:
            sys.exit(f"termux-clipboard-get: {r.stderr.strip()}")
        return r.stdout
    if args.file:
        with open(args.file, encoding="utf-8") as f:
            return f.read()
    if not sys.stdin.isatty():
        return sys.stdin.read()
    sys.exit("нет текста: укажи файл, --clipboard или передай текст в stdin")


def synth_wav(text, voice, out_wav, pause):
    model = tb.load_model()
    paras = [p for p in tb.paragraphs_of(text) if p.strip()]
    if not paras:
        sys.exit("пустой текст после чистки")
    total = 0
    with wave.open(out_wav, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(tb.SR)
        for pi, para in enumerate(paras):
            chunks = tb.split_paragraph_chunks(tb.prepare_text(para))
            for ci, chunk in enumerate(chunks):
                audio = model.apply_tts(
                    ssml_text=tb.make_ssml(chunk), speaker=voice, sample_rate=tb.SR)
                arr = audio.clamp(-1, 1).squeeze().cpu().numpy().astype(np.float32)
                wav.writeframes((arr * 32767).astype("<i2").tobytes())
                total += len(arr)
                if ci < len(chunks) - 1:
                    tb.write_silence(wav, 0.25)
                if pi < len(paras) - 1 and ci == len(chunks) - 1:
                    tb.write_silence(wav, pause)
    return total / tb.SR


def encode(src_wav, dst, fmt):
    tmp = dst + ".tmp." + fmt
    if fmt == "mp3":
        codec = ["-ar", "44100", "-c:a", "libmp3lame", "-b:a", "160k"]
    else:
        codec = ["-c:a", "libopus", "-b:a", "48k", "-vbr", "on"]
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", src_wav, "-ac", "1"]
                   + codec + [tmp], check=True)
    os.replace(tmp, dst)


def post_status(audio_url, endpoint, timeout=5):
    url = audio_url.replace("/audio?", "/" + endpoint + "?", 1)
    req = urllib.request.Request(url, data=b"", method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        r.read()


def play_wav(path, duration):
    if not shutil.which("termux-media-player"):
        sys.exit("нет termux-media-player: установи Termux:API")
    subprocess.run(["termux-media-player", "stop"], stdout=subprocess.DEVNULL,
                   stderr=subprocess.DEVNULL)
    r = subprocess.run(["termux-media-player", "play", path], capture_output=True, text=True)
    if r.returncode != 0:
        sys.exit(f"termux-media-player: {(r.stderr or r.stdout).strip()}")
    deadline = time.monotonic() + duration + 15
    time.sleep(0.4)
    while time.monotonic() < deadline:
        info = subprocess.run(["termux-media-player", "info"], capture_output=True,
                              text=True).stdout
        if "Playing" not in info:
            break
        time.sleep(0.25)
    subprocess.run(["termux-media-player", "stop"], stdout=subprocess.DEVNULL,
                   stderr=subprocess.DEVNULL)


def main():
    def stop(signum, frame):
        raise SystemExit(143)

    signal.signal(signal.SIGTERM, stop)
    ap = argparse.ArgumentParser(description="Silero v5 TTS (Termux, один голос)")
    ap.add_argument("file", nargs="?", help="txt-файл с текстом")
    ap.add_argument("--clipboard", action="store_true", help="взять текст из буфера (Termux:API)")
    ap.add_argument("--voice", choices=SPEAKERS, default="xenia", help="голос (по умолчанию xenia)")
    ap.add_argument("--pause", type=float, default=0.35, help="пауза между абзацами, сек")
    ap.add_argument("--out", default="", help="сохранить в файл (.wav/.opus/.mp3)")
    ap.add_argument("--no-play", action="store_true", help="не воспроизводить")
    ap.add_argument("--android-url", default="", help="отправить WAV POST-ом (плеер приложения)")
    ap.add_argument("--dry-run", action="store_true", help="показать нормализованный текст")
    args = ap.parse_args()

    text = read_text(args)
    paras = [p.strip() for p in tb.paragraphs_of(text) if p.strip()]
    if not paras:
        sys.exit("пустой текст")

    if args.dry_run:
        print("\n\n".join(tb.prepare_text(p) for p in paras))
        return

    parent = os.path.dirname(os.path.abspath(args.out)) if args.out else ""
    if parent:
        os.makedirs(parent, exist_ok=True)

    fmt = ""
    if args.out:
        ext = os.path.splitext(args.out)[1].lower()
        if ext == ".wav":
            fmt = "wav"
        elif ext in (".opus", ".ogg"):
            fmt = "opus"
        elif ext == ".mp3":
            fmt = "mp3"
        else:
            sys.exit("--out должен быть .wav, .opus или .mp3")
    if args.no_play and not args.out and not args.android_url:
        sys.exit("с --no-play укажи --out")

    need_wake = not args.no_play or bool(args.android_url)
    wake = shutil.which("termux-wake-lock")
    if wake and need_wake:
        subprocess.run([wake], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    if args.android_url:
        try:
            post_status(args.android_url, "alive")
        except Exception:
            pass

    fd, tmp_wav = tempfile.mkstemp(prefix=".speak_", suffix=".wav", dir=HERE)
    os.close(fd)
    try:
        duration = synth_wav("\n\n".join(paras), args.voice, tmp_wav, args.pause)
        if args.out:
            if fmt == "wav":
                shutil.copyfile(tmp_wav, args.out)
            else:
                encode(tmp_wav, args.out, fmt)
        if args.android_url:
            try:
                with open(tmp_wav, "rb") as f:
                    data = f.read()
                req = urllib.request.Request(args.android_url, data=data,
                                             headers={"Content-Type": "audio/wav"})
                with urllib.request.urlopen(req, timeout=120) as r:
                    r.read()
            except Exception as e:
                print(f"android-url: {e}", file=sys.stderr)
                return
        elif not args.no_play:
            play_wav(tmp_wav, duration)
    except BaseException as e:
        if isinstance(e, SystemExit) and e.code == 143:
            raise
        notify(f"TTS ошибка: {e}")
        if args.android_url:
            try:
                post_status(args.android_url, "error")
            except Exception:
                pass
        raise
    finally:
        if os.path.exists(tmp_wav):
            os.remove(tmp_wav)
        if wake and need_wake:
            unlock = os.path.join(os.path.dirname(wake), "termux-wake-unlock")
            if os.path.exists(unlock):
                subprocess.run([unlock], check=False, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL)


if __name__ == "__main__":
    main()