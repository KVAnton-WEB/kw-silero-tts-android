#!/usr/bin/env python3
"""Silero v5 TTS для Termux: чистый текст, голос Silero, воспроизведение или стрим в приложение.

Модель живёт в фоновом worker-процессе до 20 минут простоя (TTS_IDLE_SECONDS).
"""
import argparse
import errno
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
import unicodedata
import urllib.error
import urllib.request
import warnings
import wave

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import numpy as np

SPEAKERS = ["aidar", "baya", "kseniya", "xenia", "eugene"]
SOCK_PATH = os.path.join(HERE, ".speak.sock")
LOCK_PATH = os.path.join(HERE, ".speak.lock")
MODEL_PATH = os.path.join(HERE, "v5_6_ru.pt")
DEFAULT_IDLE = 20 * 60
SR = 48000
TORCH_THREADS = 1
MAX_CHARS = 600
STREAM_MIN_CHARS = 120
STREAM_MAX_CHARS = 450
STREAM_FIRST_CHARS = 120
LOG_MAX_BYTES = 256 * 1024
LOG_KEEP_BYTES = 64 * 1024

_LATIN_SPECIAL = {"ß": "ss", "ø": "o", "Ø": "O", "æ": "ae", "Æ": "AE", "œ": "oe", "Œ": "OE"}
_CYR_EQUIV = {"a": "а", "e": "е", "i": "и", "o": "о", "u": "у", "y": "ы",
              "c": "с", "p": "р", "x": "х", "k": "к", "m": "м", "t": "т"}
_CYR = {"А": "а", "Б": "бэ", "В": "вэ", "Г": "гэ", "Д": "дэ", "Е": "э", "Ж": "жэ",
        "З": "зэ", "И": "и", "Й": "и краткое", "К": "кэ", "Л": "эл", "М": "эм",
        "Н": "эн", "О": "о", "П": "пэ", "Р": "эр", "С": "эс", "Т": "тэ", "У": "у",
        "Ф": "эф", "Х": "ха", "Ц": "цэ", "Ч": "чэ", "Ш": "ша", "Щ": "ща",
        "Ъ": "твёрдый знак", "Ы": "ы", "Ь": "мягкий знак", "Э": "э", "Ю": "ю", "Я": "я"}
_CLEAN = {"\u00ad": "", "\u00a0": " ", "\u2007": " ", "\u202f": " ", "\u2009": " ",
          "\u200b": "", "\u2060": "", "\u2026": "...",
          "\u2010": "-", "\u2011": "-", "\u2043": "-", "\u2212": "-"}
_CAPS_RE = re.compile(r"\b[А-ЯЁ]{2,}\b")
_RN = None
_RN_TRIED = False

LATIN_RULES = [
    ("shch", "щ"), ("sch", "щ"), ("llu", "ллю"), ("sh", "ш"), ("ch", "ч"),
    ("zh", "ж"), ("kh", "х"), ("ts", "ц"), ("ya", "я"), ("yu", "ю"),
    ("yo", "ё"), ("ye", "е"), ("qu", "кв"), ("ph", "ф"), ("th", "т"),
    ("ck", "к"), ("oo", "у"), ("ee", "и"), ("ue", "уэ"), ("ou", "ау"),
]
LATIN_LETTERS = {
    "a": "а", "b": "б", "c": "к", "d": "д", "e": "е", "f": "ф", "g": "г",
    "h": "х", "i": "и", "j": "дж", "k": "к", "l": "л", "m": "м", "n": "н",
    "o": "о", "p": "п", "q": "к", "r": "р", "s": "с", "t": "т", "u": "у",
    "v": "в", "w": "в", "x": "кс", "y": "и", "z": "з",
}


def _strip_latin_accents(text):
    out = []
    for i, ch in enumerate(text):
        if ord(ch) > 127 and ch.isalpha():
            if ch in _LATIN_SPECIAL:
                out.append(_LATIN_SPECIAL[ch])
                continue
            try:
                name = unicodedata.name(ch)
            except ValueError:
                name = ""
            if name.startswith("LATIN"):
                base = "".join(c for c in unicodedata.normalize("NFKD", ch)
                               if not unicodedata.combining(c))
                if base and base.isascii():
                    near_cyr = ((i > 0 and "\u0400" <= text[i - 1] <= "\u04ff")
                                or (i + 1 < len(text) and "\u0400" <= text[i + 1] <= "\u04ff"))
                    out.append(_CYR_EQUIV[base] if near_cyr and base in _CYR_EQUIV else base)
                    continue
        out.append(ch)
    return "".join(out)


def _normalize_text(text):
    global _RN, _RN_TRIED
    if not _RN_TRIED:
        _RN_TRIED = True
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", SyntaxWarning)
                warnings.simplefilter("ignore", DeprecationWarning)
                from ru_normalizr import Normalizer, NormalizeOptions
                _RN = Normalizer(NormalizeOptions.tts())
                _RN.normalize("1")
        except Exception:
            _RN = None
    if _RN is None or not text.strip():
        return text
    try:
        return _RN.normalize(text)
    except Exception:
        return text


def _clean_text(text):
    for bad, good in _CLEAN.items():
        text = text.replace(bad, good)
    text = re.sub(r"[ \t]{2,}", " ", text)

    def caps(m):
        w = m.group(0)
        if len(w) <= 3:
            return " ".join(_CYR.get(c, c) for c in w)
        return w.capitalize()

    text = _CAPS_RE.sub(caps, text)
    return re.sub(r"(?<=[а-яё])(?=-)(?=[а-яё])", " ", text)


def transliterate_latin(text):
    def word(w):
        low = w.lower()
        out, i = "", 0
        while i < len(low):
            for src, dst in LATIN_RULES:
                if low.startswith(src, i):
                    out += dst
                    i += len(src)
                    break
            else:
                out += LATIN_LETTERS.get(low[i], low[i])
                i += 1
        if w.isupper() and len(w) > 1:
            return out.upper()
        return out[:1].upper() + out[1:] if w[:1].isupper() else out

    return re.sub(r"[A-Za-z]+(?:[-'][A-Za-z]+)*",
                  lambda m: "-".join(word(p) for p in m.group(0).split("-")), text)


def prepare_text(text):
    return transliterate_latin(_clean_text(_normalize_text(_strip_latin_accents(text))))


def paragraphs_of(text):
    return [p.strip() for p in re.split(r"\n\s*\n|\n", text) if p.strip()]


def split_sentences(paragraph):
    parts = re.split(r"(?<=[.!?…])\s+", paragraph.strip())
    return [p.strip() for p in parts if p.strip()]


def split_long(sentence, limit=MAX_CHARS):
    if len(sentence) <= limit:
        return [sentence]
    out, start = [], 0
    while start < len(sentence):
        end = min(start + limit, len(sentence))
        if end < len(sentence):
            cut = max(sentence.rfind(" ", start, end), sentence.rfind(",", start, end) + 1)
            if cut > start:
                end = cut
        out.append(sentence[start:end].strip())
        start = end
    return [p for p in out if p]


def split_paragraph_chunks(para, limit=MAX_CHARS):
    sentences = []
    for s in split_sentences(para):
        sentences.extend(split_long(s, limit))
    chunks, cur = [], ""
    for s in sentences:
        if cur and len(cur) + 1 + len(s) > limit:
            chunks.append(cur)
            cur = s
        else:
            cur = f"{cur} {s}".strip()
    if cur:
        chunks.append(cur)
    return chunks


def split_stream_chunks(paragraphs, min_chars=STREAM_MIN_CHARS,
                        max_chars=STREAM_MAX_CHARS,
                        mid_pause=0.25, para_pause=0.35):
    if min_chars <= 0 or max_chars < min_chars:
        raise ValueError("нужно 0 < min_chars <= max_chars")
    paras = [p.strip() for p in paragraphs if p and p.strip()]
    if not paras:
        return []
    total = sum(len(p) for p in paras) + len(paras) - 1
    first_limit = min(max_chars, STREAM_FIRST_CHARS)
    first_chunk = None
    if total > first_limit:
        first_para = paras[0]
        sentences = split_sentences(first_para)
        first = sentences[0]
        rest_sentences = sentences[1:]
        if len(first) > first_limit:
            pieces = split_long(first, first_limit)
            first = pieces[0]
            rest_sentences = pieces[1:] + rest_sentences
        rest_para = " ".join(rest_sentences).strip()
        if rest_para:
            pause = mid_pause
        elif len(paras) > 1:
            pause = para_pause
        else:
            pause = 0.0
        first_chunk = [{"text": first, "pause": pause}]
        paras = ([rest_para] if rest_para else []) + paras[1:]
    parts = []
    for pi, para in enumerate(paras):
        sub = split_paragraph_chunks(para, max_chars)
        for ci, text in enumerate(sub):
            if ci < len(sub) - 1:
                pause = mid_pause
            elif pi < len(paras) - 1:
                pause = para_pause
            else:
                pause = 0.0
            parts.append({"text": text, "pause": pause})
    chunks, cur, cur_len = [], [], 0
    for part in parts:
        text = part["text"].strip()
        if not text:
            continue
        add = len(text) + (1 if cur else 0)
        if cur and cur_len + add > max_chars:
            chunks.append(cur)
            cur, cur_len = [], 0
            add = len(text)
        cur.append({"text": text, "pause": part["pause"]})
        cur_len += add
        if cur_len >= min_chars:
            chunks.append(cur)
            cur, cur_len = [], 0
    if cur:
        chunks.append(cur)
    if first_chunk:
        chunks.insert(0, first_chunk)
    return chunks


def make_ssml(text):
    s = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    s = re.sub(r"(…|\.\.\.)(?=\s+\S)", r'\1<break time="300ms"/> ', s)
    s = re.sub(r"\s+—\s+(?=\S)", ' — <break time="150ms"/> ', s)
    return f"<speak>{s}</speak>"


def write_silence(wav, seconds):
    if seconds > 0:
        frames = int(SR * seconds)
        wav.writeframes(np.zeros(frames, dtype="<i2").tobytes())
        return frames
    return 0


def load_model():
    import torch  # noqa: PLC0415
    model = torch.package.PackageImporter(MODEL_PATH).load_pickle("tts_models", "model")
    model.to(torch.device("cpu"))
    torch.set_num_threads(TORCH_THREADS)
    return model


def _android_gone(exc):
    if isinstance(exc, urllib.error.HTTPError):
        return exc.code in (400, 409)
    reason = getattr(exc, "reason", exc)
    if isinstance(reason, (ConnectionRefusedError, ConnectionResetError, BrokenPipeError)):
        return True
    return getattr(reason, "errno", None) in (
        errno.ECONNREFUSED, errno.ECONNRESET, errno.EPIPE
    )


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
    paras = [p for p in paragraphs_of(text) if p.strip()]
    if not paras:
        raise ValueError("пустой текст после чистки")
    total = 0
    with wave.open(out_wav, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(SR)
        for pi, para in enumerate(paras):
            if on_chunk:
                on_chunk()
            chunks = split_paragraph_chunks(prepare_text(para))
            for ci, chunk in enumerate(chunks):
                if on_chunk:
                    on_chunk()
                arr = synth_text(model, chunk, voice, on_tick=on_chunk)
                if arr is None or not len(arr):
                    continue
                wav.writeframes((arr * 32767).astype("<i2").tobytes())
                total += len(arr)
                if ci < len(chunks) - 1:
                    total += write_silence(wav, 0.25)
                if pi < len(paras) - 1 and ci == len(chunks) - 1:
                    total += write_silence(wav, pause)
    return total / SR


def post_status(audio_url, endpoint, timeout=5):
    url = audio_url.replace("/audio?", "/" + endpoint + "?", 1)
    req = urllib.request.Request(url, data=b"", method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        r.read()


def send_chunk(audio_url, path, seq, timeout=120):
    url = audio_url.replace("/audio?", "/chunk?", 1) + "&seq=" + str(int(seq))
    try:
        with open(path, "rb") as f:
            data = f.read()
        req = urllib.request.Request(url, data=data,
                                     headers={"Content-Type": "audio/wav"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            r.read()
    except Cancelled:
        raise
    except Exception as e:
        if _android_gone(e):
            raise Cancelled() from e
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
    for kwargs in ({"ssml_text": make_ssml(text)}, {"text": text}):
        try:
            audio = model.apply_tts(speaker=voice, sample_rate=SR, **kwargs)
            arr = _to_numpy(audio)
            return arr if len(arr) else None
        except Exception:
            traceback.print_exc()
    sentences = split_sentences(text)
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
        wav.setframerate(SR)
        for part in parts:
            arr = synth_text(model, part.get("text", ""), voice, on_tick=on_tick)
            if arr is not None and len(arr):
                wav.writeframes((arr * 32767).astype("<i2").tobytes())
                total_frames += len(arr)
                produced = True
            pause = float(part.get("pause") or 0)
            total_frames += write_silence(wav, pause)
    return (total_frames / SR) if produced else 0.0


def stream_to_android(text, model, voice, audio_url, pause=0.35,
                      min_chars=STREAM_MIN_CHARS,
                      max_chars=STREAM_MAX_CHARS, on_tick=None):
    paras = [prepare_text(p) for p in paragraphs_of(text) if p.strip()]
    if not paras:
        raise ValueError("пустой текст после чистки")
    chunks = split_stream_chunks(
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
            send_chunk(audio_url, tmp_chunk, sent)
            sent += 1
            total += duration
        if sent == 0:
            raise RuntimeError("не удалось синтезировать текст")
        try:
            post_status(audio_url, "done")
        except Exception as e:
            if _android_gone(e):
                raise Cancelled() from e
            raise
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


def _trim_log(log_path):
    try:
        if os.path.getsize(log_path) <= LOG_MAX_BYTES:
            return
        with open(log_path, "rb") as f:
            f.seek(-LOG_KEEP_BYTES, os.SEEK_END)
            data = f.read()
        with open(log_path, "wb") as f:
            f.write(data)
    except OSError:
        pass


def _ensure_daemon():
    s = _try_connect()
    if s:
        return s
    log_path = os.path.join(HERE, "speak.log")
    _trim_log(log_path)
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
    wake = shutil.which("termux-wake-lock")
    if wake:
        subprocess.run([wake], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    last_hb = [0.0]

    def tick():
        now = time.monotonic()
        if android_url and now - last_hb[0] >= 20:
            try:
                post_status(android_url, "alive", timeout=2)
            except Exception as e:
                if _android_gone(e):
                    raise Cancelled() from e
            last_hb[0] = time.monotonic()
        _poll_job(listener, conn, pending)

    try:
        if android_url:
            try:
                post_status(android_url, "alive", timeout=2)
            except Exception as e:
                if _android_gone(e):
                    raise Cancelled() from e
            last_hb[0] = time.monotonic()
        if state["model"] is None:
            state["model"] = load_model()
        if android_url:
            return stream_to_android(
                text, state["model"], voice, android_url, pause=pause,
                on_tick=tick,
            )
        fd, tmp_wav = tempfile.mkstemp(prefix=".speak_", suffix=".wav", dir=HERE)
        os.close(fd)
        try:
            tick()
            duration = synth_wav(text, state["model"], voice, tmp_wav, pause, on_chunk=tick)
            play_wav(tmp_wav, duration, on_tick=tick)
            return {"duration": duration}
        finally:
            if os.path.exists(tmp_wav):
                os.remove(tmp_wav)
    except Cancelled:
        raise
    except BaseException as e:
        if isinstance(e, SystemExit) and e.code in (0, 143):
            raise
        traceback.print_exc()
        if isinstance(e, AudioPostError):
            raise
        notify(f"TTS ошибка: {e}")
        if android_url:
            try:
                post_status(android_url, "error")
            except Exception:
                pass
        raise
    finally:
        if wake:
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
                if isinstance(e, SystemExit) and e.code in (0, 143):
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
    ap = argparse.ArgumentParser(description="Silero v5 TTS (Termux)")
    ap.add_argument("file", nargs="?", help="txt-файл с текстом")
    ap.add_argument("--clipboard", action="store_true", help="взять текст из буфера (Termux:API)")
    ap.add_argument("--voice", choices=SPEAKERS, default="xenia", help="голос (по умолчанию xenia)")
    ap.add_argument("--pause", type=float, default=0.35, help="пауза между абзацами, сек")
    ap.add_argument("--android-url", default="", help="отправить WAV POST-ом (плеер приложения)")
    ap.add_argument("--dry-run", action="store_true", help="показать нормализованный текст")
    args = ap.parse_args()

    text = read_text(args)
    paras = [p.strip() for p in paragraphs_of(text) if p.strip()]
    if not paras:
        sys.exit("пустой текст")

    if args.dry_run:
        print("\n\n".join(prepare_text(p) for p in paras))
        return

    if args.android_url:
        try:
            post_status(args.android_url, "alive")
        except Exception:
            pass

    req = {
        "text": "\n\n".join(paras),
        "voice": args.voice,
        "pause": args.pause,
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