"""The demo pages' server: serves qa/demo/pages and keeps each page's latest result in memory.

The pages judge themselves (pages/common.js) and POST their result here, so the runner reads the
verdict from this process, never from the agent. Standard library only.

  python3 qa/demo/server.py [--port 0]     prints {"url": ...} on its first line, serves until killed

GET  /<page>.html, /common.js        the pages
POST /result?task=<task>             the page's result (JSON); the latest one per task is kept
GET  /result?task=<task>             that result, or {} if none
POST /reset                          forget all results (before each run)
"""

from __future__ import annotations

import argparse
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

PAGES = Path(__file__).resolve().with_name("pages")
TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".css": "text/css"}
MAX_BODY = 8 * 1024 * 1024


class DemoServer:
    def __init__(self, host: str = "127.0.0.1", port: int = 0):
        self.results: dict[str, dict] = {}
        self._lock = threading.Lock()
        server = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, code: int, body: bytes, ctype: str = "application/json") -> None:
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                url = urlsplit(self.path)
                if url.path == "/result":
                    task = parse_qs(url.query).get("task", [""])[0]
                    self._send(200, json.dumps(server.result(task)).encode())
                    return
                name = url.path.lstrip("/") or "index.html"
                path = (PAGES / name).resolve()
                if path.parent != PAGES or not path.is_file() or path.suffix not in TYPES:
                    self._send(404, b"", "text/plain")
                    return
                self._send(200, path.read_bytes(), TYPES[path.suffix])

            def do_POST(self):
                url = urlsplit(self.path)
                n = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(min(n, MAX_BODY))
                if url.path == "/reset":
                    with server._lock:
                        server.results.clear()
                    self._send(204, b"")
                    return
                if url.path != "/result":
                    self._send(404, b"", "text/plain")
                    return
                try:
                    data = json.loads(body or b"{}")
                except ValueError:
                    self._send(400, b"", "text/plain")
                    return
                task = parse_qs(url.query).get("task", [""])[0] or str(data.get("task", ""))
                with server._lock:
                    server.results[task] = data
                self._send(204, b"")

        self.server = ThreadingHTTPServer((host, port), Handler)
        self.url = f"http://{host}:{self.server.server_address[1]}/"
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def result(self, task: str) -> dict:
        with self._lock:
            return dict(self.results.get(task) or {})

    def reset(self) -> None:
        with self._lock:
            self.results.clear()

    def start(self) -> "DemoServer":
        self._thread.start()
        return self

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=0)
    a = ap.parse_args()
    s = DemoServer(port=a.port).start()
    print(json.dumps({"url": s.url}), flush=True)
    try:
        sys.stdin.read() if not sys.stdin.isatty() else threading.Event().wait()
    except KeyboardInterrupt:
        pass
    s.close()


if __name__ == "__main__":
    main()
