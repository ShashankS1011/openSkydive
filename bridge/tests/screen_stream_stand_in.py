#!/usr/bin/env python3
"""A stand-in for the macOS screen stream helper: the same arguments, shared memory and pipe protocol, in Python.

Frames are filled with the low byte of their sequence number (blue), the sequence's next byte (green)
and 0x7F (red). Test-only flags make it fail the ways the real helper can:
``--fail permission|usage`` (exit before ready), ``--silent`` (never ready), ``--frames N`` (then stay
alive but publish nothing more), ``--exit-after N`` (exit with a stream error after N frames), and
``--window-script x,y,w,h,state;...`` (the tracked window's place, one entry per frame, the last kept).
"""

import argparse
import json
import mmap
import os
import struct
import sys
import threading
import time

import _posixshmem

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from openskydive_bridge import screen_stream as ss  # noqa: E402

PAGE = 16384


def fail(code, kind, message):
    sys.stderr.write(json.dumps({"error": kind, "message": message}) + "\n")
    sys.stderr.flush()
    os._exit(code)


def unlink(name):
    try:
        _posixshmem.shm_unlink(name)
    except FileNotFoundError:  # the reader unlinks it as soon as it has mapped it
        pass


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--shm")
    p.add_argument("--fps", type=int, default=60)
    p.add_argument("--slots", type=int, default=3)
    p.add_argument("--rect")
    p.add_argument("--track-window", type=int, default=0)
    p.add_argument("--window", type=int, default=0)
    p.add_argument("--scale", type=float)
    p.add_argument("--synthetic", default="8x4")
    p.add_argument("--fail")
    p.add_argument("--silent", action="store_true")
    p.add_argument("--frames", type=int, default=0)
    p.add_argument("--exit-after", type=int, default=0)
    p.add_argument("--window-script", default="")
    p.add_argument("--idle-after", type=int, default=0)
    p.add_argument("--no-frames", action="store_true")
    # as the helper: a callback whose frame is not published (no pixels, another status) before the idle ones
    p.add_argument("--unpublished-before-idle", action="store_true")
    # as the helper: the app in front, published each tick (--front-pid; --front-is-own flags it as openSkydive's)
    p.add_argument("--front-own")
    p.add_argument("--front-pid", type=int, default=4242)
    p.add_argument("--front-is-own", action="store_true")
    p.add_argument("--front-once", action="store_true")  # read once, then never again (a stalled helper)
    a = p.parse_args()
    if a.fail == "permission":
        fail(3, "permission", "ScreenCaptureKit refused (stand-in). Grant Screen Recording, then retry.")
    if a.fail == "usage":
        fail(2, "usage", "rect is not inside any display (stand-in)")
    if a.silent:
        time.sleep(60)
        return
    w, h = (int(v) for v in a.synthetic.split("x"))
    window_id = a.window or a.track_window
    mode = 1 if a.window else 0
    region = tuple(float(v) for v in a.rect.split(",")) if a.rect else (0.0, 0.0, float(w), float(h))
    if mode == 1:
        region = (0.0, 0.0, w / 2, h / 2)
    script = [tuple(float(v) for v in item.split(",")) for item in a.window_script.split(";") if item]
    stride = (w * 4 * h + PAGE - 1) // PAGE * PAGE
    size = PAGE + stride * a.slots
    fd = _posixshmem.shm_open(a.shm, os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600)
    os.ftruncate(fd, size)
    mm = mmap.mmap(fd, size)
    os.close(fd)
    ss._HEAD.pack_into(mm, 0, ss.MAGIC, ss.VERSION, w, h, w * 4, 0x42475241, a.slots, 0, PAGE, stride,
                       *region, w / region[2], h / region[3], 0, 0, os.getpid(), window_id, mode)

    def place(n):
        if not script:
            return (0.0, 0.0, 0.0, 0.0, 0)
        x, y, ww, wh, state = script[min(n, len(script) - 1)]
        return (x, y, ww, wh, int(state))

    def set_window(n, wseq=[0]):
        x, y, ww, wh, state = place(n)
        wseq[0] += 2
        ss._WINDOW.pack_into(mm, ss._WINDOW_AT, wseq[0], x, y, ww, wh, state, time.monotonic_ns())
        return x, y, ww, wh, state

    if window_id:
        set_window(0)

    def watch_stdin():
        while os.read(0, 256):
            pass
        unlink(a.shm)
        os._exit(0)

    threading.Thread(target=watch_stdin, daemon=True).start()
    out = sys.stdout.buffer
    out.write((json.dumps({"ready": True, "shm": a.shm, "size": size, "width": w, "height": h,
                           "pid": os.getpid(), "source": "stand-in"}) + "\n").encode())
    out.flush()
    os.set_blocking(1, False)
    seq = 0
    confirm = [0, 0, False]  # lock, idle count, a callback since the last publish was not published

    front = [0]

    def front_now():
        if not a.front_own or (a.front_once and front[0]):
            return
        front[0] += 2
        t = time.clock_gettime_ns(getattr(time, "CLOCK_UPTIME_RAW", time.CLOCK_MONOTONIC))
        ss._FRONT.pack_into(mm, ss._FRONT_AT, front[0], a.front_pid, t, 1 if a.front_is_own else 0)

    front_now()

    def confirmed(is_idle):
        confirm[1] += is_idle
        confirm[0] += 2
        t = time.clock_gettime_ns(getattr(time, "CLOCK_UPTIME_RAW", time.CLOCK_MONOTONIC))
        ss._CONFIRM.pack_into(mm, ss._CONFIRM_AT, confirm[0], 0 if confirm[2] else seq, t, confirm[1])

    while a.no_frames:  # ready, but no callback ever comes
        time.sleep(0.05)
    while True:
        front_now()
        if a.idle_after and seq >= a.idle_after:
            if a.unpublished_before_idle and not confirm[2]:
                confirm[2] = True  # as the helper's ``dropped``: nothing is vouched for until the next publish
                confirmed(0)
            confirmed(1)  # nothing new on screen: an idle callback each tick
            time.sleep(1 / a.fps)
            continue
        if (a.frames and seq >= a.frames) or (a.exit_after and seq >= a.exit_after):
            if a.exit_after:
                unlink(a.shm)
                fail(4, "stream", "stream stopped: the display was disconnected (stand-in)")
            time.sleep(0.05)
            continue
        seq += 1
        slot = (seq - 1) % a.slots
        meta = ss.SLOT_TABLE + slot * ss.SLOT_META
        gen = struct.unpack_from("<Q", mm, meta)[0]
        struct.pack_into("<Q", mm, meta, gen + 1)
        start = PAGE + slot * stride
        mm[start:start + w * h * 4] = bytes((seq & 0xFF, (seq >> 8) & 0xFF, 0x7F, 0xFF)) * (w * h)
        win = set_window(seq) if window_id else (0.0, 0.0, 0.0, 0.0, 0)
        t = time.clock_gettime_ns(getattr(time, "CLOCK_UPTIME_RAW", time.CLOCK_MONOTONIC))
        ss._SLOT.pack_into(mm, meta, gen + 1, seq, t, t, t, t, *win)
        struct.pack_into("<Q", mm, meta, gen + 2)
        struct.pack_into("<Q", mm, ss._SEEN, seq)
        struct.pack_into("<Q", mm, ss._LATEST, seq)
        confirmed(0)
        try:
            os.write(1, struct.pack("<Q", seq))
        except BlockingIOError:
            pass
        except BrokenPipeError:
            os._exit(0)
        time.sleep(1 / a.fps)


if __name__ == "__main__":
    main()
