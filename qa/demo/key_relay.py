"""Runs on the Mac: lets a demo run on another machine reach OpenRouter without the key ever being on that machine.

  OPENROUTER_API_KEY=... DEMO_RELAY_TOKEN=... python3 key_relay.py PORT MODEL [LOGFILE]

The other machine reaches this relay only through an SSH reverse tunnel to the Mac's loopback
(ssh -R 127.0.0.1:R:127.0.0.1:PORT ...), and its model_proxy.py uses the tunnel as its upstream
(DEMO_PROXY_TEST_UPSTREAM=127.0.0.1:R), so the proxy's recording and model check run there as on the Mac. The bridge
there holds a per-session token as its key (OPENROUTER_API_KEY=<token> in its environment). This relay:
  - listens on 127.0.0.1 only;
  - forwards POST /api/v1/... only, and only when the request's bearer token equals DEMO_RELAY_TOKEN (compared in
    constant time) and the request asks for MODEL; anything else gets 403/400 and is not forwarded;
  - replaces the token with the key from its own environment and sends the request to https://openrouter.ai;
  - streams the answer back unchanged.
One line per request in LOGFILE: time, path, status, bytes, and why it was refused. No bodies, no headers, no key.
"""
from __future__ import annotations

import hmac, http.client, http.server, json, os, socketserver, ssl, sys, threading, time

UP = "openrouter.ai"
TEST_UPSTREAM = os.environ.get("DEMO_RELAY_TEST_UPSTREAM")  # host:port of a plain-HTTP stand-in, self-test only
lock = threading.Lock()


def handler(token: str, key: str, want: str, log: str | None):
    class H(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *a): pass

        def note(self, rec: dict) -> None:
            if log:
                with lock, open(log, "a") as f: f.write(json.dumps({"t": time.time(), "path": self.path, **rec}) + "\n")

        def refuse(self, code: int, why: str) -> None:
            msg = json.dumps({"error": {"message": f"demo key relay: {why}"}}).encode()
            self.send_response(code); self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(msg))); self.send_header("Connection", "close"); self.end_headers()
            self.wfile.write(msg)
            self.note({"status": code, "refused": why})

        def do_GET(self): self.refuse(405, "only POST is relayed")

        def do_POST(self):
            body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            given = (self.headers.get("Authorization") or "").removeprefix("Bearer ").strip()
            if not hmac.compare_digest(given.encode(), token.encode()):
                return self.refuse(403, "wrong or missing token")
            if not self.path.startswith("/api/v1/"):
                return self.refuse(403, "path not relayed")
            try:
                model = json.loads(body).get("model")
            except (ValueError, AttributeError):
                model = None
            if model != want:
                return self.refuse(400, f"model {model!r} is not {want!r}")
            hdrs = {k: v for k, v in self.headers.items()
                    if k.lower() not in ("host", "authorization", "accept-encoding", "connection", "content-length")}
            hdrs.update({"Host": TEST_UPSTREAM or UP, "Authorization": f"Bearer {key}", "Accept-Encoding": "identity",
                         "Content-Length": str(len(body))})
            c = (http.client.HTTPConnection(TEST_UPSTREAM, timeout=30) if TEST_UPSTREAM else
                 http.client.HTTPSConnection(UP, context=ssl.create_default_context(), timeout=300))
            try:
                c.request("POST", self.path, body, hdrs)
                r = c.getresponse()
            except OSError as e:
                return self.refuse(502, f"upstream unreachable: {type(e).__name__}")
            self.send_response(r.status)
            for k, v in r.getheaders():
                if k.lower() not in ("transfer-encoding", "connection", "content-length", "content-encoding"):
                    self.send_header(k, v)
            self.send_header("Transfer-Encoding", "chunked"); self.send_header("Connection", "close")
            self.end_headers()
            n = 0
            while True:
                chunk = r.read1(65536)
                if not chunk: break
                n += len(chunk)
                self.wfile.write(b"%x\r\n%s\r\n" % (len(chunk), chunk)); self.wfile.flush()
            self.wfile.write(b"0\r\n\r\n"); self.wfile.flush()
            c.close()
            self.note({"status": r.status, "req_bytes": len(body), "resp_bytes": n})
    return H


class S(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True


if __name__ == "__main__":
    port, want = int(sys.argv[1]), sys.argv[2]
    log = sys.argv[3] if len(sys.argv) > 3 else None
    key, token = os.environ.get("OPENROUTER_API_KEY", ""), os.environ.get("DEMO_RELAY_TOKEN", "")
    if not key or len(token) < 24:
        sys.exit("key_relay: OPENROUTER_API_KEY must be set and DEMO_RELAY_TOKEN at least 24 characters")
    print(f"key relay on 127.0.0.1:{port} -> {TEST_UPSTREAM or UP} (model {want})", flush=True)
    S(("127.0.0.1", port), handler(token, key, want, log)).serve_forever()
