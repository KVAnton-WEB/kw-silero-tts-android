import contextlib
import http.server
import io
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import wave

import numpy as np

import speak_share


class FakeAudio:
    def __init__(self, n=480):
        self.a = (np.ones(n, dtype=np.float32) * 0.1)

    def clamp(self, lo, hi):
        return self

    def squeeze(self):
        return self

    def cpu(self):
        return self

    def numpy(self):
        return self.a


class FakeModel:
    def __init__(self, fail_text=None):
        self.calls = []
        self.fail_text = fail_text

    def apply_tts(self, text=None, ssml_text=None, speaker=None, sample_rate=None):
        self.calls.append(text if text is not None else ssml_text)
        source = text or ssml_text or ""
        if self.fail_text and self.fail_text in source:
            raise ValueError("boom")
        return FakeAudio()


class Handler(http.server.BaseHTTPRequestHandler):
    seen = []
    fail_audio = False
    fail_status = 500

    def do_POST(self):
        Handler.seen.append((self.command, self.path))
        n = int(self.headers.get("Content-Length", "0"))
        if n:
            self.rfile.read(n)
        status = Handler.fail_status if Handler.fail_audio and (
            self.path.startswith("/audio?") or self.path.startswith("/chunk?")
        ) else 200
        self.send_response(status)
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"ok")

    def log_message(self, *args):
        pass


class PostStatusTest(unittest.TestCase):
    @staticmethod
    def serve(server, count=1):
        def run():
            for _ in range(count):
                server.handle_request()
        t = threading.Thread(target=run, daemon=True)
        t.start()
        return t

    def test_posts_to_alive_path_keeping_query(self):
        server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        t = self.serve(server)
        try:
            Handler.seen = []
            url = "http://127.0.0.1:%d/audio?gen=7&token=abc" % server.server_port
            speak_share.post_status(url, "alive")
            self.assertEqual(Handler.seen, [("POST", "/alive?gen=7&token=abc")])
        finally:
            server.server_close()
            t.join(timeout=2)

    def test_done_and_chunk_paths_keep_query(self):
        server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        t = self.serve(server, 2)
        fd, path = tempfile.mkstemp()
        os.write(fd, b"RIFF")
        os.close(fd)
        try:
            Handler.seen = []
            url = "http://127.0.0.1:%d/audio?gen=7&token=abc" % server.server_port
            speak_share.send_chunk(url, path, 3)
            speak_share.post_status(url, "done")
            self.assertEqual(
                Handler.seen,
                [("POST", "/chunk?gen=7&token=abc&seq=3"),
                 ("POST", "/done?gen=7&token=abc")],
            )
        finally:
            os.unlink(path)
            server.server_close()
            t.join(timeout=2)

    def test_chunk_post_error_reports_error_path(self):
        server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        t = self.serve(server, 2)
        fd, path = tempfile.mkstemp()
        os.write(fd, b"RIFF")
        os.close(fd)
        try:
            Handler.seen = []
            Handler.fail_audio = True
            url = "http://127.0.0.1:%d/audio?gen=7&token=abc" % server.server_port
            with self.assertRaises(Exception):
                speak_share.send_chunk(url, path, 0)
            self.assertEqual(
                Handler.seen,
                [("POST", "/chunk?gen=7&token=abc&seq=0"),
                 ("POST", "/error?gen=7&token=abc")],
            )
        finally:
            Handler.fail_audio = False
            Handler.fail_status = 500
            os.unlink(path)
            server.server_close()
            t.join(timeout=2)

    def test_chunk_409_is_cancelled_without_error_post(self):
        server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        t = self.serve(server, 1)
        fd, path = tempfile.mkstemp()
        os.write(fd, b"RIFF")
        os.close(fd)
        try:
            Handler.seen = []
            Handler.fail_audio = True
            Handler.fail_status = 409
            url = "http://127.0.0.1:%d/audio?gen=7&token=abc" % server.server_port
            with self.assertRaises(speak_share.Cancelled):
                speak_share.send_chunk(url, path, 0)
            self.assertEqual(Handler.seen, [("POST", "/chunk?gen=7&token=abc&seq=0")])
        finally:
            Handler.fail_audio = False
            Handler.fail_status = 500
            os.unlink(path)
            server.server_close()
            t.join(timeout=2)

    def test_chunk_connection_refused_is_cancelled(self):
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()
        fd, path = tempfile.mkstemp()
        os.write(fd, b"RIFF")
        os.close(fd)
        try:
            url = "http://127.0.0.1:%d/audio?gen=7&token=abc" % port
            with self.assertRaises(speak_share.Cancelled):
                speak_share.send_chunk(url, path, 0)
        finally:
            os.unlink(path)


class StreamHandler(http.server.BaseHTTPRequestHandler):
    requests = []
    done_status = 200

    def do_POST(self):
        n = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(n) if n else b""
        StreamHandler.requests.append((self.path, len(body), body[:4]))
        status = StreamHandler.done_status if self.path.startswith("/done?") else 200
        self.send_response(status)
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"ok")

    def log_message(self, *args):
        pass


class StreamToAndroidTest(unittest.TestCase):
    def serve(self, server):
        stop = threading.Event()

        def run():
            server.timeout = 0.1
            while not stop.is_set():
                server.handle_request()

        t = threading.Thread(target=run, daemon=True)
        t.start()
        return t, stop

    def test_streams_chunks_in_order_then_done(self):
        server = http.server.HTTPServer(("127.0.0.1", 0), StreamHandler)
        StreamHandler.requests = []
        t, stop = self.serve(server)
        try:
            url = "http://127.0.0.1:%d/audio?gen=3&token=t" % server.server_port
            model = FakeModel()
            text = (
                "Первое предложение для озвучки. Второе предложение тоже довольно длинное.\n\n"
                "Третий абзац здесь."
            )
            result = speak_share.stream_to_android(
                text, model, "xenia", url, pause=0.35,
                min_chars=20, max_chars=45,
            )
            self.assertGreater(result["chunks"], 1)
            paths = [r[0] for r in StreamHandler.requests]
            self.assertTrue(paths[0].startswith("/chunk?gen=3&token=t&seq=0"))
            self.assertTrue(paths[-1].startswith("/done?gen=3&token=t"))
            seqs = [int(p.split("seq=")[1]) for p in paths[:-1]]
            self.assertEqual(seqs, list(range(len(seqs))))
            for path, size, magic in StreamHandler.requests[:-1]:
                self.assertGreater(size, 44)
                self.assertEqual(magic, b"RIFF")
        finally:
            stop.set()
            t.join(timeout=2)
            server.server_close()

    def test_bad_sentence_does_not_abort_stream(self):
        server = http.server.HTTPServer(("127.0.0.1", 0), StreamHandler)
        StreamHandler.requests = []
        t, stop = self.serve(server)
        try:
            url = "http://127.0.0.1:%d/audio?gen=4&token=t" % server.server_port
            model = FakeModel(fail_text="Плохой")
            text = "Первый абзац. Плохой абзац.\n\nТретий абзац."
            with contextlib.redirect_stderr(io.StringIO()):
                result = speak_share.stream_to_android(
                    text, model, "xenia", url, pause=0.35,
                    min_chars=10, max_chars=60,
                )
            self.assertGreaterEqual(result["chunks"], 1)
            self.assertTrue(StreamHandler.requests[-1][0].startswith("/done?gen=4&token=t"))
        finally:
            stop.set()
            t.join(timeout=2)
            server.server_close()

    def test_punctuation_text_is_not_sent_to_model(self):
        model = FakeModel()
        self.assertIsNone(speak_share.synth_text(model, "*** ... !!!", "xenia"))
        self.assertEqual(model.calls, [])

    def test_synth_wav_skips_punctuation_paragraph(self):
        fd, path = tempfile.mkstemp(suffix=".wav")
        os.close(fd)
        try:
            model = FakeModel()
            duration = speak_share.synth_wav(
                "Привет.\n\n***\n\nПока.", model, "xenia", path, 0.35
            )
            self.assertGreater(duration, 0)
            self.assertTrue(all("***" not in call for call in model.calls))
            with wave.open(path, "rb") as w:
                self.assertGreater(w.getnframes(), 0)
        finally:
            os.unlink(path)

    def test_stream_skips_punctuation_paragraph(self):
        server = http.server.HTTPServer(("127.0.0.1", 0), StreamHandler)
        StreamHandler.requests = []
        t, stop = self.serve(server)
        try:
            url = "http://127.0.0.1:%d/audio?gen=5&token=t" % server.server_port
            model = FakeModel()
            result = speak_share.stream_to_android(
                "Первый абзац.\n\n***\n\nВторой абзац.",
                model, "xenia", url, min_chars=30, max_chars=60,
            )
            self.assertEqual(result["chunks"], 1)
            self.assertTrue(StreamHandler.requests[-1][0].startswith("/done?gen=5&token=t"))
            self.assertTrue(all("***" not in c for c in model.calls))
        finally:
            stop.set()
            t.join(timeout=2)
            server.server_close()

    def test_done_409_is_cancelled(self):
        server = http.server.HTTPServer(("127.0.0.1", 0), StreamHandler)
        StreamHandler.requests = []
        StreamHandler.done_status = 409
        t, stop = self.serve(server)
        try:
            url = "http://127.0.0.1:%d/audio?gen=6&token=t" % server.server_port
            with self.assertRaises(speak_share.Cancelled):
                speak_share.stream_to_android(
                    "Привет.", FakeModel(), "xenia", url, min_chars=1, max_chars=100
                )
        finally:
            StreamHandler.done_status = 200
            stop.set()
            t.join(timeout=2)
            server.server_close()

    def test_synth_wav_duration_includes_pauses(self):
        fd, path = tempfile.mkstemp(suffix=".wav")
        os.close(fd)
        try:
            model = FakeModel()
            duration = speak_share.synth_wav(
                "Привет.\n\nПока.", model, "xenia", path, 0.35
            )
            with wave.open(path, "rb") as w:
                self.assertAlmostEqual(
                    duration, w.getnframes() / w.getframerate(), places=6
                )
        finally:
            os.unlink(path)


class StreamChunksTest(unittest.TestCase):
    def test_chunks_respect_max_and_keep_text(self):
        paras = [
            "Короткое предложение. Ещё одно предложение.",
            "Третье предложение в другом абзаце.",
        ]
        chunks = speak_share.split_stream_chunks(
            paras, min_chars=30, max_chars=60, mid_pause=0.25, para_pause=0.35
        )
        self.assertGreater(len(chunks), 1)
        for chunk in chunks:
            total = sum(len(p["text"]) for p in chunk) + len(chunk) - 1
            self.assertLessEqual(total, 60)
        joined = " ".join(p["text"] for c in chunks for p in c)
        self.assertEqual(
            joined,
            "Короткое предложение. Ещё одно предложение. "
            "Третье предложение в другом абзаце.",
        )
        parts = [p for c in chunks for p in c]
        self.assertEqual(parts[-1]["pause"], 0.0)
        self.assertIn(0.35, [p["pause"] for p in parts])

    def test_long_sentence_split_to_max(self):
        text = " ".join(["слово"] * 40)
        chunks = speak_share.split_stream_chunks([text], min_chars=20, max_chars=50)
        for chunk in chunks:
            total = sum(len(p["text"]) for p in chunk) + len(chunk) - 1
            self.assertLessEqual(total, 50)
        self.assertEqual(" ".join(p["text"] for c in chunks for p in c), text)

    def test_short_paragraphs_are_joined_with_paragraph_pauses(self):
        chunks = speak_share.split_stream_chunks(
            ["Раз.", "Два.", "Три."],
            min_chars=10, max_chars=50, para_pause=0.35,
        )
        self.assertEqual(len(chunks), 1)
        self.assertEqual([p["text"] for p in chunks[0]], ["Раз.", "Два.", "Три."])
        self.assertEqual([p["pause"] for p in chunks[0]], [0.35, 0.35, 0.0])

    def test_first_chunk_is_short_first_sentence(self):
        first = "Первое короткое предложение."
        second = "Второе длинное предложение " + " ".join(["слово"] * 60) + "."
        chunks = speak_share.split_stream_chunks([first + " " + second])
        self.assertEqual(chunks[0], [{"text": first, "pause": 0.25}])
        self.assertGreater(len(chunks[1][0]["text"]), 120)
        joined = " ".join(p["text"] for c in chunks for p in c)
        self.assertEqual(joined, first + " " + second)

    def test_first_chunk_caps_long_first_sentence(self):
        text = " ".join(["слово"] * 40) + "."
        chunks = speak_share.split_stream_chunks([text])
        self.assertGreater(len(chunks), 1)
        self.assertLessEqual(len(chunks[0][0]["text"]), speak_share.STREAM_FIRST_CHARS)
        joined = " ".join(p["text"] for c in chunks for p in c)
        self.assertEqual(joined, text)

    def test_empty_paragraphs_return_no_chunks(self):
        self.assertEqual(speak_share.split_stream_chunks(["", "   "]), [])


class TextPrepTest(unittest.TestCase):
    def test_transliterates_latin(self):
        self.assertEqual(speak_share.transliterate_latin("Hello"), "Хелло")

    def test_make_ssml_escapes_and_inserts_breaks(self):
        self.assertEqual(
            speak_share.make_ssml("a & b... c — d"),
            '<speak>a &amp; b...<break time="300ms"/>  c — <break time="150ms"/> d</speak>',
        )

    def test_prepare_text_cleans_invisible_and_caps(self):
        self.assertEqual(
            speak_share.prepare_text("ИСХОД\u00a0текст"), "Исход текст"
        )


class LogTrimTest(unittest.TestCase):
    def test_trim_log_keeps_tail(self):
        fd, path = tempfile.mkstemp()
        os.close(fd)
        try:
            with open(path, "wb") as f:
                f.write(b"x" * (speak_share.LOG_MAX_BYTES + 1000) + b"TAIL")
            speak_share._trim_log(path)
            with open(path, "rb") as f:
                data = f.read()
            self.assertEqual(len(data), speak_share.LOG_KEEP_BYTES)
            self.assertTrue(data.endswith(b"TAIL"))
        finally:
            os.unlink(path)


class ProcessJobSignalTest(unittest.TestCase):
    def test_sigterm_exit_not_reported_as_error(self):
        orig_load, orig_notify, orig_post = (
            speak_share.load_model, speak_share.notify, speak_share.post_status
        )
        try:
            for code in (0, 143):
                calls = []

                def fake_load(c=code):
                    raise SystemExit(c)

                speak_share.load_model = fake_load
                speak_share.notify = lambda msg: calls.append(("notify", msg))
                speak_share.post_status = lambda url, ep, timeout=5: calls.append(("post", ep))
                stderr = io.StringIO()
                with self.assertRaises(SystemExit) as cm, \
                        contextlib.redirect_stderr(stderr):
                    speak_share.process_job(
                        {"text": "Привет", "voice": "xenia",
                         "android_url": "http://127.0.0.1:1/audio?gen=1&token=t"},
                        {"model": None}, None, None, [None],
                    )
                self.assertEqual(cm.exception.code, code)
                self.assertEqual(calls, [("post", "alive")])
                self.assertEqual(stderr.getvalue(), "")
        finally:
            speak_share.load_model = orig_load
            speak_share.notify = orig_notify
            speak_share.post_status = orig_post


class WorkerTest(unittest.TestCase):
    def test_worker_exits_after_idle_and_removes_socket(self):
        for path in (speak_share.SOCK_PATH, speak_share.LOCK_PATH):
            try:
                os.unlink(path)
            except FileNotFoundError:
                pass
        env = os.environ.copy()
        env["TTS_IDLE_SECONDS"] = "1"
        p = subprocess.Popen(
            [sys.executable, os.path.abspath(speak_share.__file__), "--serve"],
            env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        try:
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline and not os.path.exists(speak_share.SOCK_PATH):
                time.sleep(0.05)
            self.assertTrue(os.path.exists(speak_share.SOCK_PATH))
            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            s.connect(speak_share.SOCK_PATH)
            s.sendall(b"not-json\n")
            s.close()
            self.assertEqual(p.wait(timeout=5), 0)
            self.assertFalse(os.path.exists(speak_share.SOCK_PATH))
        finally:
            if p.poll() is None:
                p.kill()
                p.wait()
            for path in (speak_share.SOCK_PATH, speak_share.LOCK_PATH):
                try:
                    os.unlink(path)
                except FileNotFoundError:
                    pass


if __name__ == "__main__":
    unittest.main()