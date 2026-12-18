"""Recording reverse proxy to OpenRouter for the demo bench, with a model check.

python model_proxy.py PORT LOGFILE MODEL [PIN]

The bridge is pointed here as provider custom (OPENSKYDIVE_API_BASE=http://127.0.0.1:PORT/api/v1), which is the
same OpenAI-compatible client the bridge uses for its default provider openrouter. Every request is forwarded to
https://openrouter.ai unchanged except for two routing and accounting fields, added only when the request has none:
  provider: {"order": [PIN], "allow_fallbacks": false}   so every call is served by the same upstream (PIN, e.g.
                                                          anthropic); without PIN OpenRouter picks one per call
  usage: {"include": true}                                so the response carries cached tokens and cost
A request naming another model than MODEL is not forwarded: it gets a 400 here and is logged with model_ok false.

One JSON line per call, the fields of qa/live/rec_proxy.py (start, first_byte, end, ms, ttfb_ms, path, model,
stream, req_bytes, status, usage, chars) plus:
  resp_model   the model the response says answered
  served_by    the upstream OpenRouter says served it
  model_ok     resp_model is MODEL (or MODEL with a -YYYYMMDD snapshot suffix) and, with PIN, served_by is PIN
  cached       usage.prompt_tokens_details.cached_tokens (None when the response does not say)
  tools        the names of the tools the model called in this response (computer_use, run_plan, locate, ...)
Headers (the key included) pass through and are never logged; request bodies are not stored.
"""
from __future__ import annotations

import http.client, http.server, json, os, re, socketserver, ssl, sys, threading, time

UP = "openrouter.ai"
TEST_UPSTREAM = os.environ.get("DEMO_PROXY_TEST_UPSTREAM")  # host:port of a plain-HTTP stand-in, self-test only
lock = threading.Lock()


def model_matches(want: str, got: str | None) -> bool:
    return bool(got) and (got == want or re.fullmatch(re.escape(want) + r"-\d{8}", got) is not None)


def summarize(body: bytes, ctype: str) -> dict:
    out, kinds, usage, model, served, tools = {}, {}, None, None, None, []
    try:
        if "event-stream" in ctype:
            events = []
            for line in body.decode("utf-8", "replace").splitlines():
                if line.startswith("data:") and line[5:].strip() not in ("", "[DONE]"):
                    try: events.append(json.loads(line[5:]))
                    except ValueError: pass
        else:
            events = [json.loads(body)]
        for e in events:
            model = e.get("model") or model
            served = e.get("provider") or served
            usage = e.get("usage") or usage
            for ch in e.get("choices") or []:
                m = ch.get("delta") or ch.get("message") or {}
                for k in ("content", "reasoning_content", "reasoning"):
                    if isinstance(m.get(k), str) and m[k]: kinds[k] = kinds.get(k, 0) + len(m[k])
                for tc in m.get("tool_calls") or []:
                    kinds["tool_args"] = kinds.get("tool_args", 0) + len((tc.get("function") or {}).get("arguments") or "")
                    name = (tc.get("function") or {}).get("name")
                    if name:  # a stream names each call once, in its first piece
                        tools.append(name)
    except Exception as ex:  # keep the proxy alive
        out["parse_error"] = repr(ex)[:200]
    details = (usage or {}).get("prompt_tokens_details") or {}
    out.update(chars=kinds, usage=usage, resp_model=model, served_by=served, cached=details.get("cached_tokens"), tools=tools)
    return out


def handler(want: str, pin: str | None, log: str):
    class H(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *a): pass

        def write(self, rec: dict) -> None:
            with lock, open(log, "a") as f: f.write(json.dumps(rec) + "\n")

        def do_POST(self):
            t0 = time.time()
            body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            try: req = json.loads(body)
            except ValueError: req = {}
            rec = dict(start=t0, path=self.path, model=req.get("model"), stream=bool(req.get("stream")),
                       tag=self.headers.get("x-bench-tag"))
            if isinstance(req, dict) and req.get("model") != want:
                msg = json.dumps({"error": {"message": f"demo proxy: model {req.get('model')!r} is not {want!r}"}}).encode()
                self.send_response(400); self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(msg))); self.end_headers(); self.wfile.write(msg)
                self.write({**rec, "end": time.time(), "status": 400, "model_ok": False, "refused": "requested model"})
                return
            injected = []
            if isinstance(req, dict) and req:
                if pin and "provider" not in req:
                    req["provider"] = {"order": [pin], "allow_fallbacks": False}; injected.append("provider")
                if "usage" not in req:
                    req["usage"] = {"include": True}; injected.append("usage")
                if injected: body = json.dumps(req).encode()
            hdrs = {k: v for k, v in self.headers.items() if k.lower() not in ("host", "accept-encoding", "connection", "content-length")}
            hdrs.update({"Host": TEST_UPSTREAM or UP, "Accept-Encoding": "identity", "Content-Length": str(len(body))})
            c = (http.client.HTTPConnection(TEST_UPSTREAM, timeout=30) if TEST_UPSTREAM else
                 http.client.HTTPSConnection(UP, context=ssl.create_default_context(), timeout=300))
            c.request("POST", self.path, body, hdrs)
            r = c.getresponse()
            t1 = time.time()
            self.send_response(r.status)
            for k, v in r.getheaders():
                if k.lower() not in ("transfer-encoding", "connection", "content-length", "content-encoding"):
                    self.send_header(k, v)
            self.send_header("Transfer-Encoding", "chunked"); self.send_header("Connection", "close")
            self.end_headers()
            buf = bytearray()
            while True:
                chunk = r.read1(65536)
                if not chunk: break
                buf += chunk
                self.wfile.write(b"%x\r\n%s\r\n" % (len(chunk), chunk)); self.wfile.flush()
            self.wfile.write(b"0\r\n\r\n"); self.wfile.flush()
            t2 = time.time()
            rec.update(first_byte=t1, end=t2, ms=round((t2 - t0) * 1000, 1), ttfb_ms=round((t1 - t0) * 1000, 1),
                       req_bytes=len(body), status=r.status, injected=injected)
            rec.update(summarize(bytes(buf), r.getheader("content-type") or ""))
            if r.status >= 400:
                rec["error_body"] = bytes(buf[:300]).decode("utf-8", "replace")
                rec["model_ok"] = None  # no answer to check; the run records the failure itself
            else:
                served_ok = not pin or (rec.get("served_by") or "").strip().lower() == pin.lower()
                rec["model_ok"] = model_matches(want, rec.get("resp_model")) and served_ok
            self.write(rec)
            c.close()
    return H


class S(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True


if __name__ == "__main__":
    port, log, want = int(sys.argv[1]), sys.argv[2], sys.argv[3]
    pin = sys.argv[4] if len(sys.argv) > 4 and sys.argv[4] else None
    print(f"proxy on 127.0.0.1:{port} -> {TEST_UPSTREAM or UP} (model {want}, upstream {pin or 'any'})", flush=True)
    S(("127.0.0.1", port), handler(want, pin, log)).serve_forever()
