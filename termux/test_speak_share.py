import http.server
import threading
import unittest

import speak_share


class Handler(http.server.BaseHTTPRequestHandler):
    seen = []

    def do_POST(self):
        Handler.seen.append((self.command, self.path))
        self.send_response(200)
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"ok")

    def log_message(self, *args):
        pass


class PostStatusTest(unittest.TestCase):
    def test_posts_to_alive_path_keeping_query(self):
        server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        t = threading.Thread(target=server.handle_request, daemon=True)
        t.start()
        try:
            Handler.seen = []
            url = "http://127.0.0.1:%d/audio?gen=7&token=abc" % server.server_port
            speak_share.post_status(url, "alive")
            self.assertEqual(Handler.seen, [("POST", "/alive?gen=7&token=abc")])
        finally:
            server.server_close()
            t.join(timeout=2)


if __name__ == "__main__":
    unittest.main()