#!/usr/bin/env python3
"""Measure where a guest's pointer really lands when a VNC client moves it.

Connects to a VNC display without a password (QEMU's own, or vnc_pointer_relay.py in front of it), sends a fixed list
of pointer moves and reads the picture back over the same connection to find the guest's arrow. Prints one line per
move and a summary. It sends pointer moves only: no button and no key is ever pressed.

  measure_pointer.py --port 5911                           one VNC event per move, straight to QEMU (the baseline)
  measure_pointer.py --port 5910                           the same moves through the relay
  measure_pointer.py --port 5911 --step 110 --gap 0.035    split each move here, to try other steps and gaps

How a move is measured: the guest pointer is first pushed into the top left corner in slow small steps and walked to
the start point. Its real place A is read from the picture. Then the move to the target is sent, and the landing place
L is read once it has stopped changing. The error is L - (A + target - start), per axis, in pixels.

Needs: a guest that draws the standard arrow pointer (black outline, white inside) into the picture, guest pointer
acceleration off, and nothing else moving the pointer meanwhile. A move whose start or landing cannot be read with
certainty (no arrow found, or more than one thing that looks like it) is reported as unread and left out of the summary.
"""
import argparse, socket, struct, sys, time

WALK_STEP, WALK_GAP = 40, 0.08          # the slow, safe way of getting to a start point
ARROW_ROWS = 10                         # rows of the arrow that must match, counted from its tip


class Vnc:
    def __init__(self, port):
        self.s = socket.create_connection(("127.0.0.1", port), 10)
        self.s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        if not self.rd(12).startswith(b"RFB 003."): sys.exit("not a VNC server")
        self.s.sendall(b"RFB 003.008\n")
        if 1 not in self.rd(self.rd(1)[0]): sys.exit("the display asks for a password; this tool needs one without")
        self.s.sendall(b"\x01")
        if struct.unpack(">I", self.rd(4))[0]: sys.exit("the server refused the connection")
        self.s.sendall(b"\x01")                                             # shared
        self.w, self.h = struct.unpack(">HH", self.rd(4)); self.rd(16)
        self.rd(struct.unpack(">I", self.rd(4))[0])
        # 32 bits per pixel, little-endian, so the bytes of a pixel are blue, green, red, unused; raw encoding only
        self.s.sendall(struct.pack(">BxxxBBBBHHHBBBxxx", 0, 32, 24, 0, 1, 255, 255, 255, 16, 8, 0))
        self.s.sendall(struct.pack(">BxHi", 2, 1, 0))
        self.fb = bytearray(self.w * self.h * 4)

    def rd(self, n):
        b = bytearray()
        while len(b) < n:
            d = self.s.recv(min(n - len(b), 1 << 20))
            if not d: sys.exit("the server closed the connection")
            b += d
        return bytes(b)

    def ptr(self, x, y):
        self.s.sendall(struct.pack(">BBHH", 5, 0, x, y))

    def frame(self):
        """Ask for the whole picture and wait for it."""
        self.s.sendall(struct.pack(">BBHHHH", 3, 0, 0, 0, self.w, self.h))
        while True:
            t = self.rd(1)[0]
            if t == 0:
                for _ in range(struct.unpack(">xH", self.rd(3))[0]):
                    x, y, w, h, enc = struct.unpack(">HHHHi", self.rd(12))
                    if enc != 0: sys.exit("the server sent an encoding that was not asked for (%d)" % enc)
                    data = self.rd(w * h * 4)
                    for r in range(h):
                        o = ((y + r) * self.w + x) * 4
                        self.fb[o:o + w * 4] = data[r * w * 4:(r + 1) * w * 4]
                return
            elif t == 1: self.rd(6 * struct.unpack(">xHH", self.rd(5))[1])
            elif t == 2: pass
            elif t == 3: self.rd(struct.unpack(">3xI", self.rd(7))[0])
            else: sys.exit("unexpected message %d from the server" % t)

    def arrow(self):
        """Tip of the guest's arrow pointer in the current picture, or None unless exactly one is found."""
        self.frame()
        n = self.w * self.h
        dark = bytes(1 if v < 40 else 0 for v in range(256)); light = bytes(1 if v > 215 else 0 for v in range(256))
        k = w = None
        for c in range(3):
            ch = bytes(self.fb[c::4])
            a = int.from_bytes(ch.translate(dark), "big"); b = int.from_bytes(ch.translate(light), "big")
            k = a if k is None else k & a; w = b if w is None else w & b
        cls = (k + 2 * w).to_bytes(n, "big")                                 # per pixel: 1 black, 2 white, 0 other
        rows = [b"\1" if r == 0 else b"\1" + b"\2" * (r - 1) + b"\1" for r in range(ARROW_ROWS)]
        last = rows[-1]; found = []; i = cls.find(last)
        while i >= 0:
            x, y = i % self.w, i // self.w - (ARROW_ROWS - 1)
            if y >= 0 and x + len(last) <= self.w and all(cls.startswith(rows[r], (y + r) * self.w + x) for r in range(ARROW_ROWS)):
                found.append((x, y))
            i = cls.find(last, i + 1)
        return found[0] if len(found) == 1 else None

    def settled(self, limit=4.0):
        """The arrow's place once two readings in a row agree."""
        end = time.monotonic() + limit; prev = None
        while time.monotonic() < end:
            time.sleep(0.25); p = self.arrow()
            if p is not None and p == prev: return p
            prev = p
        return None

    def glide(self, a, b, step, gap):
        n = max(abs(b[0] - a[0]), abs(b[1] - a[1]), 1); k = 1 if step <= 0 else -(-n // step)
        for i in range(1, k + 1):
            self.ptr(a[0] + (b[0] - a[0]) * i // k, a[1] + (b[1] - a[1]) * i // k)
            if i < k or step > 0: time.sleep(gap)


def moves(w, h, count):
    """A fixed list of (start, target) pairs: the same on every run, spread over the screen, small and large moves."""
    state = 20261213
    def rnd(lo, hi):
        nonlocal state
        state = (1103515245 * state + 12345) % (1 << 31)
        return lo + (state >> 8) % (hi - lo + 1)
    out = []
    while len(out) < count:
        s = (rnd(20, w - 30), rnd(20, h - 40)); t = (rnd(20, w - 30), rnd(20, h - 40))
        if s != t: out.append((s, t))
    return out


def main():
    ap = argparse.ArgumentParser(description="Measure where a guest's pointer lands when a VNC client moves it.")
    ap.add_argument("--port", type=int, required=True, help="VNC port on 127.0.0.1 (QEMU's display, or the relay)")
    ap.add_argument("--step", type=int, default=0, help="split each move into steps of at most this many pixels (0: one event)")
    ap.add_argument("--gap", type=float, default=0.035, help="seconds between those steps")
    ap.add_argument("--count", type=int, default=30, help="number of moves")
    ap.add_argument("--label", default="", help="text for the first column")
    a = ap.parse_args()
    v = Vnc(a.port)
    print("# screen %dx%d, port %d, step %d, gap %g, %d moves" % (v.w, v.h, a.port, a.step, a.gap, a.count))
    print("label\tmove\tstart_x\tstart_y\ttarget_x\ttarget_y\tdistance\tfound_start_x\tfound_start_y\tlanded_x\tlanded_y\terror_x\terror_y")
    errs = []; unread = 0
    for i, (s, t) in enumerate(moves(v.w, v.h, a.count), 1):
        far = (v.w - 1, v.h - 1)
        v.ptr(*far); time.sleep(WALK_GAP)                    # on a fresh position the first event moves nothing
        v.glide(far, (0, 0), WALK_STEP, WALK_GAP)            # into the corner, slowly
        v.glide((0, 0), s, WALK_STEP, WALK_GAP)
        A = v.settled()
        v.glide(s, t, a.step, a.gap)
        L = v.settled() if A else None
        dist = max(abs(t[0] - s[0]), abs(t[1] - s[1]))
        if not A or not L:
            unread += 1
            print("%s\t%d\t%d\t%d\t%d\t%d\t%d\t%s\t%s\tunread\tunread\t\t" % (a.label, i, s[0], s[1], t[0], t[1], dist, A[0] if A else "unread", A[1] if A else "unread"))
        else:
            ex, ey = L[0] - (A[0] + t[0] - s[0]), L[1] - (A[1] + t[1] - s[1])
            errs.append((max(abs(ex), abs(ey)), dist))
            print("%s\t%d\t%d\t%d\t%d\t%d\t%d\t%d\t%d\t%d\t%d\t%d\t%d" % (a.label, i, s[0], s[1], t[0], t[1], dist, A[0], A[1], L[0], L[1], ex, ey))
        sys.stdout.flush()
    e = sorted(x for x, _ in errs); n = len(e)
    if n:
        big = [x for x, d in errs if d > 127]; small = [x for x, d in errs if d <= 127]
        print("# read %d of %d moves (%d unread). On target (error 0): %d. Within 2 pixels: %d. Median error %d, largest %d pixels."
              % (n, a.count, unread, e.count(0), sum(1 for x in e if x <= 2), e[n // 2], e[-1]))
        print("# moves of at most 127 pixels: %d on target of %d. Longer moves: %d on target of %d."
              % (small.count(0), len(small), big.count(0), len(big)))
    else:
        print("# no move could be read (%d unread): is the standard arrow pointer visible in the picture?" % unread)


if __name__ == "__main__":
    main()
