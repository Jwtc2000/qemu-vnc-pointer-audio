#!/usr/bin/env python3
"""Pointer-smoothing relay in front of a QEMU guest's loopback VNC display.

Why: the guest has an ordinary (relative) PS/2 mouse. QEMU turns each VNC pointer position into "moved by dx, dy". Measured
on QEMU 11 (software emulation) with a Windows 95 guest: one such move is cut off at 127 pixels, and a move that follows
another within a few milliseconds is lost altogether. A tap in a phone viewer is one big jump, and a finger drag is many moves
in quick succession, so the guest pointer ends up somewhere else ("two pointers drifting apart").

What it does: passes everything through untouched except the viewer's pointer messages, which it re-sends as steps of at
most STEP pixels, GAP seconds apart (moves the viewer sends faster than that are merged: only the newest place counts). On a viewer's first pointer message it first pushes the guest pointer into the top
left corner, so both sides start from the same known place. Listens on 127.0.0.1 only; connects to 127.0.0.1 only.

Environment: SMOOTH_LISTEN (default 5910), SMOOTH_TARGET (default 5911), SMOOTH_STEP (110), SMOOTH_GAP (0.035).
"""
import os, select, socket, struct, sys, threading, time

LISTEN = int(os.environ.get("SMOOTH_LISTEN", "5910"))
TARGET = int(os.environ.get("SMOOTH_TARGET", "5911"))
STEP = int(os.environ.get("SMOOTH_STEP", "110"))
GAP = float(os.environ.get("SMOOTH_GAP", "0.035"))
HOME_FROM = (1279, 1023)      # far enough to reach the corner from anywhere on a screen up to 1280 x 1024


def pipe(src, dst):
    try:
        while True:
            b = src.recv(65536)
            if not b: break
            dst.sendall(b)
    except OSError:
        pass
    finally:
        for s in (src, dst):
            try: s.shutdown(socket.SHUT_RDWR)
            except OSError: pass


class Viewer:
    def __init__(self, c, q):
        self.c, self.q = c, q
        self.pos = None; self.mask = 0; self.last = 0.0

    def rd(self, n):
        b = b""
        while len(b) < n:
            d = self.c.recv(n - len(b))
            if not d: raise EOFError
            b += d
        return b

    def ptr(self, mask, x, y):
        wait = self.last + GAP - time.monotonic()
        if wait > 0: time.sleep(wait)
        self.q.sendall(struct.pack(">BBHH", 5, mask, x, y)); self.last = time.monotonic()

    def glide(self, mask, x, y):
        cx, cy = self.pos
        n = max(abs(x - cx), abs(y - cy), 1)
        k = -(-n // STEP)
        for i in range(1, k + 1):
            self.ptr(mask, cx + (x - cx) * i // k, cy + (y - cy) * i // k)
        self.pos = (x, y)

    def pointer(self, mask, x, y):
        if self.pos is None:                       # first pointer message: put the guest pointer in the corner
            self.ptr(0, *HOME_FROM); self.pos = HOME_FROM
            self.glide(0, 0, 0)
        if (x, y) != self.pos: self.glide(self.mask, x, y)     # travel with the buttons as they were
        self.ptr(mask, x, y)
        self.mask = mask

    def run(self):
        c, q, rd = self.c, self.q, self.rd
        v = rd(12); q.sendall(v)
        if v[:11] in (b"RFB 003.007", b"RFB 003.008"): q.sendall(rd(1))      # chosen security type (the display offers "none")
        q.sendall(rd(1))                                                      # shared flag
        while True:
            t = rd(1); k = t[0]
            if k == 5:
                mask, x, y = struct.unpack(">BHH", rd(5))
                while select.select([c], [], [], 0)[0]:        # more waiting already: keep only the newest place
                    nxt = c.recv(6, socket.MSG_PEEK)
                    if len(nxt) < 6 or nxt[0] != 5 or nxt[1] != mask: break
                    _, x, y = struct.unpack(">BHH", rd(6)[1:])
                self.pointer(mask, x, y)
            elif k == 0: q.sendall(t + rd(19))
            elif k == 2:
                h = rd(3); n = struct.unpack(">H", h[1:])[0]; q.sendall(t + h + rd(4 * n))
            elif k == 3: q.sendall(t + rd(9))
            elif k == 4: q.sendall(t + rd(7))
            elif k == 6:
                h = rd(7); n = abs(struct.unpack(">i", h[3:])[0]); q.sendall(t + h + (rd(n) if n else b""))
            elif k == 255:
                sub = rd(1)
                if sub[0] == 0: q.sendall(t + sub + rd(10))                   # QEMU extended key event
                elif sub[0] == 1:
                    op = rd(2); q.sendall(t + sub + op + (rd(6) if op == b"\0\2" else b""))    # QEMU audio on / off / format
                else: q.sendall(t + sub); break
            else:
                q.sendall(t); break                 # a message this relay does not know: stop interpreting
        pipe(c, q)                                  # ... and pass the rest through as it comes


def serve(c):
    try:
        q = socket.create_connection(("127.0.0.1", TARGET), 5)
    except OSError:
        c.close(); return
    q.settimeout(None)
    for s in (c, q): s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    threading.Thread(target=pipe, args=(q, c), daemon=True).start()
    try: Viewer(c, q).run()
    except (EOFError, OSError, struct.error): pass
    finally:
        for s in (c, q):                # shutdown first: close alone leaves the other thread's recv, and the connection, alive
            try: s.shutdown(socket.SHUT_RDWR)
            except OSError: pass
            try: s.close()
            except OSError: pass


if __name__ == "__main__":
    srv = socket.socket(); srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", LISTEN)); srv.listen(8)
    while True:
        c, _ = srv.accept()
        threading.Thread(target=serve, args=(c,), daemon=True).start()
