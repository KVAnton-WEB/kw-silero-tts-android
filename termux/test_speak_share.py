import http.server
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest

import speak_share


class Handler(http.server.BaseHTTPRequestHandler):
    seen = []
    fail_audio = False

    def do_POST(self):
        Handler.seen.append((self.command, self.path))
        n = int(self.headers.get("Content-Length", "0"))
        if n:
            self.rfile.read(n)
        status = 500 if Handler.fail_audio and self.path.startswith("/audio?") else 200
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

    def test_audio_post_error_reports_error_path(self):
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
                speak_share.send_audio(url, path)
            self.assertEqual(
                Handler.seen,
                [("POST", "/audio?gen=7&token=abc"), ("POST", "/error?gen=7&token=abc")],
            )
        finally:
            Handler.fail_audio = False
            os.unlink(path)
            server.server_close()
            t.join(timeout=2)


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