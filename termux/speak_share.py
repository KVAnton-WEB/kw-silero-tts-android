#!/usr/bin/env python3
"""Silero v5 TTS для Termux: один голос, чистый текст, опционально play/save.

Модель живёт в фоновом worker-процессе до 20 минут простоя (TTS_IDLE_SECONDS).
"""
import argparse
import json
import os
import re
import select
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import traceback
import urllib.request
import wave

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import numpy as np
import tts_book as tb

SPEAKERS = ["aidar", "baya", "kseniya", "xenia", "eugene"]
SOCK_PATH = os.path.join(HERE, ".speak.sock")
LOCK_PATH = os.path.join(HERE, ".speak.lock")
DEFAULT_IDLE = 20 * 60


class Cancelled(Exception):
    pass


class AudioPostError(RuntimeError):
    pass


class WorkerError(RuntimeError):
    def __init__(self, msg, reported=False):
        super().__init__(msg)
        self.reported = reported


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


def synth_wav(text, model, voice, out_wav, pause, on_chunk=None):
    paras = [p for p in tb.paragraphs_of(text) if p.strip()]
    if not paras:
        raise ValueError("пустой текст после чистки")
    total = 0
    with wave.open(out_wav, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(tb.SR)
        for pi, para in enumerate(paras):
            if on_chunk:
                on_chunk()
            chunks = tb.split_paragraph_chunks(tb.prepare_text(para))
            for ci, chunk in enumerate(chunks):
                if on_chunk:
                    on_chunk()
                arr = synth_text(model, chunk, voice, on_tick=on_chunk)
                if arr is None or not len(arr):
                    continue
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


def send_audio(audio_url, path, timeout=120):
    try:
        with open(path, "rb") as f:
            data = f.read()
        req = urllib.request.Request(audio_url, data=data,
                                     headers={"Content-Type": "audio/wav"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            r.read()
    except Exception as e:
        try:
            post_status(audio_url, "error")
        except Exception:
            pass
        raise AudioPostError(str(e)) from e


def send_chunk(audio_url, path, seq, timeout=120):
    url = audio_url.replace("/audio?", "/chunk?", 1) + "&seq=" + str(int(seq))
    try:
        with open(path, "rb") as f:
            data = f.read()
        req = urllib.request.Request(url, data=data,
                                     headers={"Content-Type": "audio/wav"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            r.read()
    except Exception as e:
        try:
            post_status(audio_url, "error")
        except Exception:
            pass
        raise AudioPostError(str(e)) from e


_SPEECH_RE = re.compile(r"[А-Яа-яЁё]")


def has_speech(text):
    return bool(_SPEECH_RE.search(text or ""))


def _to_numpy(audio):
    arr = audio.clamp(-1, 1).squeeze().cpu().numpy().astype(np.float32)
    return np.asarray(arr).reshape(-1)


def synth_text(model, text, voice, on_tick=None):
    """Один фрагмент текста -> PCM float32 или None.

    Пустой/непроизносимый фрагмент не отправляем в Silero (иначе пустой SSML
    валит модель). При ошибке пробуем plain-текст и разбиение на предложения,
    чтобы один плохой фрагмент не ронял весь поток.
    """
    text = (text or "").strip()
    if not has_speech(text):
        return None
    if on_tick:
        on_tick()
    for kwargs in ({"ssml_text": tb.make_ssml(text)}, {"text": text}):
        try:
            audio = model.apply_tts(speaker=voice, sample_rate=tb.SR, **kwargs)
            arr = _to_numpy(audio)
            return arr if len(arr) else None
        except Exception:
            traceback.print_exc()
    sentences = tb.split_sentences(text)
    if len(sentences) > 1:
        arrays = []
        for sentence in sentences:
            arr = synth_text(model, sentence, voice, on_tick=on_tick)
            if arr is not None and len(arr):
                arrays.append(arr)
        if arrays:
            return np.concatenate(arrays)
    return None


def synth_chunk_wav(model, voice, parts, out_path, on_tick=None):
    """Синтез чанка (список частей с паузами) в отдельный WAV."""
    total_frames = 0
    produced = False
    with wave.open(out_path, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(tb.SR)
        for part in parts:
            arr = synth_text(model, part.get("text", ""), voice, on_tick=on_tick)
            if arr is not None and len(arr):
                wav.writeframes((arr * 32767).astype("<i2").tobytes())
                total_frames += len(arr)
                produced = True
            pause = float(part.get("pause") or 0)
            if pause > 0:
                tb.write_silence(wav, pause)
                total_frames += int(tb.SR * pause)
    return (total_frames / tb.SR) if produced else 0.0


def stream_to_android(text, model, voice, audio_url, pause=0.35,
                      min_chars=tb.STREAM_MIN_CHARS,
                      max_chars=tb.STREAM_MAX_CHARS, on_tick=None,
                      on_chunk_wav=None):
    paras = [tb.prepare_text(p) for p in tb.paragraphs_of(text) if p.strip()]
    if not paras:
        raise ValueError("пустой текст после чистки")
    chunks = tb.split_stream_chunks(
        paras, min_chars=min_chars, max_chars=max_chars,
        mid_pause=0.25, para_pause=pause,
    )
    if not chunks:
        raise ValueError("пустой текст после чистки")
    fd, tmp_chunk = tempfile.mkstemp(prefix=".chunk_", suffix=".wav", dir=HERE)
    os.close(fd)
    try:
        sent = 0
        total = 0.0
        for parts in chunks:
            if on_tick:
                on_tick()
            duration = synth_chunk_wav(model, voice, parts, tmp_chunk, on_tick=on_tick)
            if duration <= 0:
                continue
            if on_chunk_wav:
                on_chunk_wav(tmp_chunk)
            send_chunk(audio_url, tmp_chunk, sent)
            sent += 1
            total += duration
        if sent == 0:
            raise RuntimeError("не удалось синтезировать текст")
        post_status(audio_url, "done")
        return {"duration": total, "chunks": sent}
    finally:
        if os.path.exists(tmp_chunk):
            os.remove(tmp_chunk)


def play_wav(path, duration, on_tick=None):
    if not shutil.which("termux-media-player"):
        raise RuntimeError("нет termux-media-player: установи Termux:API")
    subprocess.run(["termux-media-player", "stop"], stdout=subprocess.DEVNULL,
                   stderr=subprocess.DEVNULL)
    r = subprocess.run(["termux-media-player", "play", path], capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"termux-media-player: {(r.stderr or r.stdout).strip()}")
    deadline = time.monotonic() + duration + 15
    try:
        time.sleep(0.4)
        while time.monotonic() < deadline:
            if on_tick:
                on_tick()
            info = subprocess.run(["termux-media-player", "info"], capture_output=True,
                                  text=True).stdout
            if "Playing" not in info:
                break
            time.sleep(0.25)
    finally:
        subprocess.run(["termux-media-player", "stop"], stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL)


# ---------------------------------------------------------------- worker


def _read_line(sock, limit=4 * 1024 * 1024):
    data = b""
    while b"\n" not in data:
        chunk = sock.recv(65536)
        if not chunk:
            break
        data += chunk
        if len(data) > limit:
            raise ValueError("слишком большой запрос")
    return data.split(b"\n", 1)[0]


def _read_request(conn):
    raw = _read_line(conn)
    if not raw:
        raise ValueError("пустой запрос")
    return json.loads(raw.decode("utf-8"))


def _send_json(conn, obj):
    conn.sendall((json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8"))


def _try_connect(timeout=0.5):
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        s.settimeout(timeout)
        s.connect(SOCK_PATH)
        s.settimeout(None)
        return s
    except OSError:
        s.close()
        return None


def _ensure_daemon():
    s = _try_connect()
    if s:
        return s
    try:
        os.unlink(SOCK_PATH)
    except FileNotFoundError:
        pass
    log_path = os.path.join(HERE, "speak.log")
    with open(log_path, "a") as log:
        subprocess.Popen(
            [sys.executable, os.path.abspath(__file__), "--serve"],
            stdin=subprocess.DEVNULL, stdout=log, stderr=log,
            start_new_session=True, close_fds=True, cwd=HERE,
        )
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        time.sleep(0.1)
        s = _try_connect()
        if s:
            return s
    raise RuntimeError("TTS worker не запустился")


def call_worker(req):
    s = _ensure_daemon()
    try:
        s.sendall((json.dumps(req, ensure_ascii=False) + "\n").encode("utf-8"))
        raw = _read_line(s)
    finally:
        s.close()
    if not raw:
        raise WorkerError("TTS worker закрыл соединение")
    resp = json.loads(raw.decode("utf-8"))
    if not resp.get("ok"):
        if resp.get("cancelled"):
            raise SystemExit(143)
        raise WorkerError(resp.get("error") or "TTS ошибка", resp.get("reported", False))
    return resp.get("result") or {}


def _poll_job(listener, conn, pending):
    r, _, _ = select.select([listener, conn], [], [], 0)
    if conn in r:
        try:
            if conn.recv(1, socket.MSG_PEEK) == b"":
                raise Cancelled()
        except BlockingIOError:
            pass
    if listener in r:
        while select.select([listener], [], [], 0)[0]:
            new_conn, _ = listener.accept()
            try:
                req = _read_request(new_conn)
            except Exception:
                new_conn.close()
                continue
            if pending[0] is not None:
                pending[0][0].close()
            pending[0] = (new_conn, req)
        raise Cancelled()


def process_job(req, state, listener, conn, pending):
    android_url = req.get("android_url") or ""
    text = req.get("text") or ""
    voice = req.get("voice") or "xenia"
    pause = float(req.get("pause", 0.35))
    out = req.get("out") or ""
    fmt = req.get("fmt") or ""
    no_play = bool(req.get("no_play"))
    need_wake = not no_play or bool(android_url)
    wake = shutil.which("termux-wake-lock")
    if wake and need_wake:
        subprocess.run([wake], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    last_hb = [0.0]

    def tick():
        now = time.monotonic()
        if android_url and now - last_hb[0] >= 20:
            try:
                post_status(android_url, "alive", timeout=2)
            except Exception:
                pass
            last_hb[0] = time.monotonic()
        _poll_job(listener, conn, pending)

    try:
        if android_url:
            try:
                post_status(android_url, "alive", timeout=2)
            except Exception:
                pass
            last_hb[0] = time.monotonic()
        if state["model"] is None:
            state["model"] = tb.load_model()
        if android_url:
            master = None
            master_wav = None

            def append_master(chunk_path):
                nonlocal master_wav
                if master is None:
                    return
                if master_wav is None:
                    fd2, master_path = tempfile.mkstemp(prefix=".master_", suffix=".wav", dir=HERE)
                    os.close(fd2)
                    master["path"] = master_path
                    master_wav = wave.open(master_path, "wb")
                    master_wav.setnchannels(1)
                    master_wav.setsampwidth(2)
                    master_wav.setframerate(tb.SR)
                with wave.open(chunk_path, "rb") as r:
                    master_wav.writeframes(r.readframes(r.getnframes()))

            if out:
                master = {}
            try:
                result = stream_to_android(
                    text, state["model"], voice, android_url, pause=pause,
                    on_tick=tick, on_chunk_wav=append_master if out else None,
                )
                if out and master and master_wav is not None:
                    master_wav.close()
                    master_wav = None
                    parent = os.path.dirname(os.path.abspath(out))
                    if parent:
                        os.makedirs(parent, exist_ok=True)
                    if fmt == "wav":
                        shutil.copyfile(master["path"], out)
                    else:
                        encode(master["path"], out, fmt)
                return result
            finally:
                if master_wav is not None:
                    try:
                        master_wav.close()
                    except Exception:
                        pass
                if master and os.path.exists(master.get("path", "")):
                    os.remove(master["path"])
        fd, tmp_wav = tempfile.mkstemp(prefix=".speak_", suffix=".wav", dir=HERE)
        os.close(fd)
        try:
            tick()
            duration = synth_wav(text, state["model"], voice, tmp_wav, pause, on_chunk=tick)
            if out:
                parent = os.path.dirname(os.path.abspath(out))
                if parent:
                    os.makedirs(parent, exist_ok=True)
                if fmt == "wav":
                    shutil.copyfile(tmp_wav, out)
                else:
                    encode(tmp_wav, out, fmt)
            if not no_play:
                play_wav(tmp_wav, duration, on_tick=tick)
            return {"duration": duration}
        finally:
            if os.path.exists(tmp_wav):
                os.remove(tmp_wav)
    except Cancelled:
        raise
    except BaseException as e:
        if isinstance(e, SystemExit) and e.code == 143:
            raise
        notify(f"TTS ошибка: {e}")
        traceback.print_exc()
        if android_url and not isinstance(e, AudioPostError):
            try:
                post_status(android_url, "error")
            except Exception:
                pass
        raise
    finally:
        if wake and need_wake:
            unlock = os.path.join(os.path.dirname(wake), "termux-wake-unlock")
            if os.path.exists(unlock):
                subprocess.run([unlock], check=False, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL)


def serve():
    import fcntl

    lock = open(LOCK_PATH, "a+")
    try:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        lock.close()
        return

    def stop(signum, frame):
        raise SystemExit(0)

    signal.signal(signal.SIGTERM, stop)
    if os.path.exists(SOCK_PATH):
        os.unlink(SOCK_PATH)
    listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    listener.bind(SOCK_PATH)
    listener.listen(4)
    state = {"model": None}
    next_job = None
    try:
        while True:
            if next_job is None:
                idle = float(os.environ.get("TTS_IDLE_SECONDS", DEFAULT_IDLE))
                listener.settimeout(idle)
                try:
                    conn, _ = listener.accept()
                except socket.timeout:
                    break
                except OSError:
                    break
                try:
                    req = _read_request(conn)
                except Exception:
                    conn.close()
                    continue
            else:
                conn, req = next_job
                next_job = None
            pending = [None]
            try:
                result = process_job(req, state, listener, conn, pending)
                resp = {"ok": True, "result": result}
            except Cancelled:
                resp = {"ok": False, "cancelled": True}
            except BaseException as e:
                if isinstance(e, SystemExit) and e.code == 0:
                    raise
                resp = {"ok": False, "error": str(e),
                        "reported": bool(req.get("android_url"))}
            try:
                _send_json(conn, resp)
            except Exception:
                pass
            try:
                conn.close()
            except Exception:
                pass
            if pending[0] is not None:
                next_job = pending[0]
    finally:
        listener.close()
        try:
            os.unlink(SOCK_PATH)
        except OSError:
            pass
        lock.close()


# ---------------------------------------------------------------- client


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

    out = os.path.abspath(os.path.expanduser(args.out)) if args.out else ""
    fmt = ""
    if out:
        ext = os.path.splitext(out)[1].lower()
        if ext == ".wav":
            fmt = "wav"
        elif ext in (".opus", ".ogg"):
            fmt = "opus"
        elif ext == ".mp3":
            fmt = "mp3"
        else:
            sys.exit("--out должен быть .wav, .opus или .mp3")
        parent = os.path.dirname(out)
        if parent:
            os.makedirs(parent, exist_ok=True)
    if args.no_play and not out and not args.android_url:
        sys.exit("с --no-play укажи --out")

    if args.android_url:
        try:
            post_status(args.android_url, "alive")
        except Exception:
            pass

    req = {
        "text": "\n\n".join(paras),
        "voice": args.voice,
        "pause": args.pause,
        "out": out,
        "fmt": fmt,
        "no_play": args.no_play,
        "android_url": args.android_url,
    }
    try:
        call_worker(req)
    except BaseException as e:
        if isinstance(e, SystemExit) and e.code == 143:
            raise
        reported = getattr(e, "reported", False)
        print(f"TTS ошибка: {e}", file=sys.stderr)
        if not reported:
            notify(f"TTS ошибка: {e}")
            if args.android_url:
                try:
                    post_status(args.android_url, "error")
                except Exception:
                    pass
        raise


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--serve":
        serve()
    else:
        main()