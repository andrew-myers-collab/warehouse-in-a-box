"""A local HTTP receiver for relay deliveries. It answers 503 to the first requests, then 200."""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class Receiver:
    def __init__(self, fail_first=2):
        self.fail_first = fail_first
        self.records = []
        self.lock = threading.Lock()
        receiver = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                with receiver.lock:
                    status = 503 if len(receiver.records) < receiver.fail_first else 200
                    try:
                        payload = json.loads(body or b"null")
                    except ValueError:
                        payload = None
                    receiver.records.append({"key": self.headers.get("Idempotency-Key", ""),
                                             "status": status, "body": payload})
                self.send_response(status)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def log_message(self, *args):
                pass  # keep the run output clean

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.server.shutdown()
        self.server.server_close()

    def delivered(self):
        """Return the set of keys that got a 2xx answer."""
        with self.lock:
            return {r["key"] for r in self.records if 200 <= r["status"] < 300}

    def snapshot(self):
        with self.lock:
            return list(self.records)
