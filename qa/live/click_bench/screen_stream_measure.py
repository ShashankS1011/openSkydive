"""Measures the bridge's macOS screen stream (openskydive_bridge.screen_stream) on the real desktop.

Two parts, reported apart (both need the helper built by scripts/build-screen-stream.sh and Screen Recording
granted to its app):

* ``--part cost`` (does not touch mouse or keyboard; opens one small Chrome window of its own profile): a page that
  animates every display frame. The model's ``locate`` time on one fixed picture, 40 calls each, without the stream,
  with the stream capturing the animated window (60 fps cap, a reader taking every frame), and without again. While
  the stream runs: frames per second, frame age at pick-up (read - arrival), the helper's CPU (both processes), this
  process's reader CPU, and the GPU's "Device Utilization %" (ioreg, no sudo).
* ``--part idle`` (does not touch mouse or keyboard): a still page; how often the helper gets ScreenCaptureKit's
  idle callbacks (``ScreenStream.confirmed``), for a region stream and a window stream.
* ``--part click`` (TAKES YOUR MOUSE AND THE FRONT, ~75 s): rerun.py's ``sck`` mode with this stream in place of
  PR #6's: the canvas plus ``--pad`` points, the window tracked, each model point mapped with
  ``Frame.to_window_picture`` and clicked with main's ``click_code``. The page's own result counts.

Usage: <bridge venv with mlx-vlm>/bin/python qa/live/click_bench/screen_stream_measure.py --part cost --out f.json
"""

import argparse
import asyncio
import json
import os
import platform
import re
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import rerun  # noqa: E402  (puts this checkout's bridge and qa/local-model first on the path)
import common  # noqa: E402

from openskydive_bridge import screen_stream as ss  # noqa: E402

ANIM = """<!DOCTYPE html><html><head><meta charset="utf-8"><title>T</title><style>
html,body{margin:0;height:100%;background:#0b0d12;overflow:hidden}
#b{position:absolute;top:40px;left:0;width:60px;height:60px;background:#2f6bff}</style></head><body><div id="b"></div>
<script>var b=document.getElementById('b');function f(t){b.style.left=(t/4%560)+'px';
b.style.top=(40+Math.sin(t/300)*30+30)+'px';requestAnimationFrame(f);}requestAnimationFrame(f);</script></body></html>"""


def cpu_seconds(pids: list[int]) -> float:
    total = 0.0
    for pid in pids:
        out = subprocess.run(["ps", "-o", "cputime=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
        if not out:
            continue
        parts = [float(p) for p in out.replace("-", ":").split(":")]
        seconds = 0.0
        for p in parts:
            seconds = seconds * 60 + p
        total += seconds
    return total


def helper_pids(stream: ss.ScreenStream) -> list[int]:
    """The helper and the copy of itself it relaunches as its own responsible process."""
    pid = stream.pid
    kids = subprocess.run(["pgrep", "-P", str(pid)], capture_output=True, text=True).stdout.split()
    return [pid] + [int(k) for k in kids]


_GPU = re.compile(r'"Device Utilization %"=(\d+)')


def gpu_percent() -> int | None:
    out = subprocess.run(["ioreg", "-r", "-d", "1", "-w", "0", "-c", "IOAccelerator"], capture_output=True,
                         text=True).stdout
    found = _GPU.findall(out)
    return max(int(v) for v in found) if found else None


class GpuSampler:
    def __init__(self):
        self.values, self._stop = [], threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def _run(self):
        while not self._stop.is_set():
            v = gpu_percent()
            if v is not None:
                self.values.append(v)
            self._stop.wait(0.5)

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, *exc):
        self._stop.set()
        self._thread.join()


def locate_ms(backend, image, n: int) -> list[float]:
    out = []
    for _ in range(n):
        t = time.monotonic()
        backend.locate(image, rerun.INSTRUCTION)
        out.append(round((time.monotonic() - t) * 1000, 1))
    return out


def serve(page: str):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            return

        def do_GET(self):
            body = page.encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def chrome_window(windows: list[dict], pid: int) -> dict | None:
    """The normal window of the Chrome we started (its main process owns its windows)."""
    found = [w for w in windows if w.get("pid") == pid and w.get("layer") == 0 and w["width"] > 200]
    return found[0] if len(found) == 1 else None


def read_frames(stream: ss.ScreenStream, seconds: float) -> dict:
    """Take every frame for ``seconds``: frames per second and each frame's age when taken."""
    ages, gaps, seq, last = [], [], 0, None
    cpu0 = time.thread_time()
    end = time.monotonic() + seconds
    first = None
    while time.monotonic() < end:
        frame = stream.wait_newer(seq, timeout=0.5)
        if frame is None:
            continue
        if first is None:
            first = (frame.seq, time.monotonic())
        ages.append(round((frame.read_ns - frame.arrival_ns) / 1e6, 2))
        if last is not None:
            gaps.append(round((frame.arrival_ns - last) / 1e6, 2))
        last, seq = frame.arrival_ns, frame.seq
    span = time.monotonic() - first[1] if first else 0
    return {"frames_taken": len(ages), "helper_frames": seq - (first[0] if first else 0) + (1 if first else 0),
            "fps_taken": round(len(ages) / span, 1) if span else 0, "age_ms": common.percentiles(ages),
            "gap_ms": common.percentiles(gaps), "reader_cpu_s": round(time.thread_time() - cpu0, 3),
            "seconds": round(span, 2)}


def cost(args) -> dict:
    from PIL import Image
    from openskydive_bridge.locate_model import Unavailable, choose

    backend = choose(os.environ)
    if isinstance(backend, Unavailable):
        return {"not_ready": backend.reason}
    backend.load()
    for _ in range(3):  # compile kernels off the clock
        backend.locate(Image.new("RGB", (720, 720), (11, 13, 18)), rerun.INSTRUCTION)
    server = serve(ANIM)
    window = common.ChromeWindow(f"http://127.0.0.1:{server.server_address[1]}/", "OSD stream cost",
                                 position=(40, 40), size=(720, 520))
    out = {"backend": type(backend).__name__, "machine": platform.platform(), "fps_cap": args.fps}
    try:
        time.sleep(4)
        found = chrome_window(ss.list_windows(), window.process.pid)
        if found is None:
            return {**out, "error": "the animation window was not found"}
        out["window"] = found
        region = (found["x"], found["y"], found["width"], found["height"])
        with ss.ScreenStream(region=region, window_id=found["id"], fps=args.fps) as stream:
            image = stream.wait_newer(0, timeout=5).image()  # the model's fixed picture: one frame of the window
        out["picture_px"] = list(image.size)
        out["model_ms_without_1"] = common.percentiles(locate_ms(backend, image, args.calls))
        with ss.ScreenStream(region=region, window_id=found["id"], fps=args.fps) as stream:
            stream.wait_newer(0, timeout=5)
            pids = helper_pids(stream)
            idle = read_frames(stream, 3)  # warm
            cpu0, t0 = cpu_seconds(pids), time.monotonic()
            box = {}
            reader = threading.Thread(target=lambda: box.update(read_frames(stream, args.seconds)))
            with GpuSampler() as gpu:
                reader.start()
                with_ms = locate_ms(backend, image, args.calls)
                reader.join()
            wall = time.monotonic() - t0
            helper_cpu = cpu_seconds(pids) - cpu0
            out["stream"] = {**box, "helper_cpu_pct": round(100 * helper_cpu / wall, 1), "wall_s": round(wall, 1),
                             "gpu_util_pct": common.percentiles(gpu.values), "warm": idle["fps_taken"],
                             "frame_px": [stream.width, stream.height], "scale": list(stream.scale)}
            out["model_ms_with"] = common.percentiles(with_ms)
            with GpuSampler() as gpu:  # the stream alone, no model
                alone = read_frames(stream, 5)
            out["stream_alone"] = {**alone, "gpu_util_pct": common.percentiles(gpu.values)}
        with GpuSampler() as gpu:
            time.sleep(5)
        out["gpu_util_pct_no_stream_no_model"] = common.percentiles(gpu.values)
        out["model_ms_without_2"] = common.percentiles(locate_ms(backend, image, args.calls))
        return out
    finally:
        window.close()
        server.shutdown()


STILL = """<!DOCTYPE html><html><head><meta charset="utf-8"><title>T</title><style>
html,body{margin:0;height:100%;background:#0b0d12}#b{position:absolute;top:80px;left:120px;width:60px;height:60px;
background:#2f6bff}</style></head><body><div id="b"></div></body></html>"""


def watch_confirmations(stream: ss.ScreenStream, seconds: float) -> dict:
    """Poll the helper's confirmation every 2 ms: idle callbacks per second and the gaps between confirmations."""
    start = stream.confirmed()
    seq0 = stream.latest_seq
    gaps, last, t_end = [], start.ns if start else None, time.monotonic() + seconds
    while time.monotonic() < t_end:
        c = stream.confirmed()
        if c is not None and c.ns != last:
            if last is not None:
                gaps.append(round((c.ns - last) / 1e6, 1))
            last = c.ns
        time.sleep(0.002)
    end = stream.confirmed()
    idle = (end.idle_count - (start.idle_count if start else 0)) if end else 0
    return {"seconds": seconds, "frames": stream.latest_seq - seq0, "idle_callbacks": idle,
            "idle_per_s": round(idle / seconds, 2), "confirmation_gap_ms": common.percentiles(gaps),
            "confirmed_age_ms_at_end": round(end.age_ms(), 1) if end else None}


def idle(args) -> dict:
    """A still window (nothing moves): how often idle callbacks come, in a region stream and a window stream."""
    server = serve(STILL)
    window = common.ChromeWindow(f"http://127.0.0.1:{server.server_address[1]}/", "OSD stream idle",
                                 position=(40, 40), size=(720, 520))
    out = {"machine": platform.platform(), "fps_cap": args.fps}
    try:
        time.sleep(4)
        found = chrome_window(ss.list_windows(), window.process.pid)
        if found is None:
            return {**out, "error": "the still window was not found"}
        out["window"] = found
        region = (found["x"] + 20, found["y"] + 60, 640, 400)  # inside the page: no title bar, no cursor
        for name, kw in (("region", {"region": region, "window_id": found["id"]}),
                         ("window", {"window_id": found["id"]})):
            with ss.ScreenStream(fps=args.fps, **kw) as stream:
                stream.wait_newer(0, timeout=5)
                time.sleep(1)
                out[name] = watch_confirmations(stream, args.seconds)
        return out
    finally:
        window.close()
        server.shutdown()


async def stream_click_run(call, app, rect: dict, backend, seconds: float, pad: int, pipeline: bool) -> dict:
    """rerun.sck_run with the bridge's screen stream: the canvas grown by ``pad`` points, the window tracked, each
    point mapped with Frame.to_window_picture (window picture at 1x) and clicked with main's click_code."""
    from openskydive_bridge.watch_click import click_code
    from openskydive_bridge.window_frames import frame_from_result, image_code, window_of

    selected = await call("computer_use", {"title": "Look", "code": image_code(app)})
    which = window_of(frame_from_result(selected, time.monotonic()).caption)
    window = which[0] if which else None
    found = [w for w in ss.list_windows() if abs(w["x"] - rect["sx"]) < 1 and abs(w["y"] - rect["sy"]) < 1
             and w.get("layer") == 0 and str(w.get("app")).startswith("Google Chrome")
             and (w["width"], w["height"]) == rerun.WINDOW["size"]]  # not the user's own Chrome at the same corner
    if not found:
        return {"error": "no window at the page's place"}
    # Chrome may list more than one window with the same bounds; the list is front to back, so the first is the page.
    region = (rect["x"] - pad, rect["y"] - pad, rect["w"] + 2 * pad, rect["h"] + 2 * pad)
    stream = ss.ScreenStream(region=region, window_id=found[0]["id"], fps=60).start()
    pids = helper_pids(stream)
    cpu0, wall0 = cpu_seconds(pids), time.monotonic()
    cycles, pending, clicked_at, click_ms = [], None, None, []

    async def click(code, sent):
        await call("computer_use", {"title": "Click", "code": code})
        click_ms.append(round((time.monotonic() - sent) * 1000, 1))

    try:
        first = await asyncio.to_thread(stream.wait_newer, 0, 5.0)
        meta = {"region_pt": list(region), "frame_px": [first.width, first.height], "frame_scale": list(first.scale),
                "pad": pad, "pipeline": pipeline, "window": found[0], "window_candidates": found, "start_window": vars(stream.start_window)}
        seq = first.seq
        started = time.monotonic()
        with GpuSampler() as gpu:
            while time.monotonic() - started < seconds:
                change = stream.window_change()
                if change:
                    meta["stopped"] = change
                    break
                cycle, t0, frames = {}, time.monotonic(), 0
                while True:
                    frame = await asyncio.to_thread(stream.wait_newer, seq, 0.5)
                    if frame is None:
                        frame = stream.latest()
                        cycle["no_new_frame"] = True
                        break
                    seq, frames = frame.seq, frames + 1
                    if clicked_at is None:
                        break
                    b, g, r = frame.bgr(*clicked_at)
                    if not rerun._blue((r, g, b)):  # noqa: SLF001
                        break
                    if time.monotonic() - t0 > 0.5:
                        cycle["unchanged"] = True
                        break
                t1 = time.monotonic()
                cycle["frame_age_ms"] = round(frame.age_ms(), 1)
                image = frame.image()
                t1b = time.monotonic()
                point = await asyncio.to_thread(backend.locate, image, rerun.INSTRUCTION)
                t2 = time.monotonic()
                wx, wy = frame.to_window_picture(point.x, point.y)
                x, y = round(wx), round(wy)
                code = click_code(app, x, y, window)
                if pending is not None and not pending.done():
                    await pending
                pending = asyncio.ensure_future(click(code, time.monotonic()))
                if not pipeline:
                    await pending
                clicked_at = (min(frame.width - 1, max(0, int(point.x))), min(frame.height - 1, max(0, int(point.y))))
                t3 = time.monotonic()
                cycle.update(frame_wait_ms=round((t1 - t0) * 1000, 1), frames_seen=frames,
                             convert_ms=round((t1b - t1) * 1000, 1), model_ms=round((t2 - t1b) * 1000, 1),
                             after_model_ms=round((t3 - t2) * 1000, 1), cycle_ms=round((t3 - t0) * 1000, 1),
                             click_pt=[x, y])
                cycles.append(cycle)
            if pending is not None:
                await pending
        wall = time.monotonic() - wall0
        meta["helper_cpu_pct"] = round(100 * (cpu_seconds(pids) - cpu0) / wall, 1)
        meta["helper_frames_per_s"] = round(stream.latest_seq / wall, 1)
        meta["gpu_util_pct"] = common.percentiles(gpu.values)
    finally:
        stream.close()
    return {**meta, "cycles_run": len(cycles),
            "parts": {name: common.percentiles([c[name] for c in cycles if name in c])
                      for name in ("frame_wait_ms", "frame_age_ms", "convert_ms", "model_ms", "after_model_ms",
                                   "cycle_ms")} | {"click_ms": common.percentiles(click_ms)},
            "cycles": cycles}


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--part", choices=("cost", "click", "idle"), required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--fps", type=int, default=60)
    parser.add_argument("--calls", type=int, default=40)
    parser.add_argument("--seconds", type=float, default=20)
    parser.add_argument("--pad", type=int, default=40)
    parser.add_argument("--pipeline", action="store_true")
    parser.add_argument("--seed", type=int, default=1)
    args = parser.parse_args()
    reason = ss.offered()
    if reason:
        sys.exit(reason)
    if args.part == "cost":
        result = cost(args)
    elif args.part == "idle":
        result = idle(args)
    else:
        rerun.sck_run = stream_click_run  # rerun.real's sck mode, with this stream
        ns = argparse.Namespace(mode="sck", pad=args.pad, pipeline=args.pipeline, seed=args.seed, out=args.out,
                                read="plain", label=f"bridge screen_stream s{args.seed}", pointer="off", side=0)
        result = asyncio.run(rerun.real(ns))
    result["commit"] = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True,
                                      cwd=HERE).stdout.strip()
    args.out.write_text(json.dumps(result, indent=1))
    print(json.dumps({k: v for k, v in result.items() if k not in ("cycles", "loop", "page_raw")}, indent=1)[:4000])
    if "loop" in result:
        print(json.dumps({k: v for k, v in result["loop"].items() if k != "cycles"}, indent=1)[:3000])
        print(json.dumps(result.get("page"), indent=1))


if __name__ == "__main__":
    main()
