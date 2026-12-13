#!/usr/bin/env python3
"""Measure where a guest's pointer really lands when a VNC client moves it.

Connects to a VNC display without a password (QEMU's own, or vnc_pointer_relay.py in front of it), sends a fixed list
of pointer moves and reads the picture back over the same connection to find the guest's arrow. Prints one line per
move and a summary. By default it sends pointer moves only: no button and no key is ever pressed.

  measure_pointer.py --port 5911                           one VNC event per move, straight to QEMU (the baseline)
  measure_pointer.py --port 5910                           the same moves through the relay
  measure_pointer.py --port 5911 --step 110 --gap 0.035    split each move here, to try other steps and gaps
  measure_pointer.py --port 5910 --mode tap  --area 90,70,590,330     taps (see below: this one presses the button)
  measure_pointer.py --port 5910 --mode drag --area 90,70,590,330     drags with the left button held

How a move is measured: the guest pointer is first pushed into the top left corner in slow small steps and walked to
the start point. Its real place A is read from the picture. Then the move to the target is sent, and the landing place
L is read once it has stopped changing. The error is L - (A + target - start), per axis, in pixels.

Taps and drags (--mode tap, --mode drag) press the left button, so they need somewhere harmless that shows where the
button went down: a paint program in the guest, with a tool that draws thin black marks on white (a pencil), its window
in front, and --area set to a rectangle of the screen that lies well inside its white canvas. Every press happens inside
that rectangle. A tap is sent the way a touch viewer sends it: one event with the button down at the target, far from
where the pointer was, and one with it up. A drag is a press at the start, one event at the target with the button held,
and a release. The mark is read from the picture: a dot for a tap, a line for a drag, and its position is compared with
where the press and the release were asked for. Before each one the right button is clicked once in the middle of the
area (it draws white on white) so that a button the guest still believes held is let go.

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

    def ptr(self, x, y, mask=0):
        self.s.sendall(struct.pack(">BBHH", 5, mask, x, y))

    def dark(self):
        """The current picture as one big number: one byte per pixel, 1 where the pixel is black."""
        self.frame()
        table = bytes(1 if v < 40 else 0 for v in range(256)); k = None
        for c in range(3):
            a = int.from_bytes(bytes(self.fb[c::4]).translate(table), "big")
            k = a if k is None else k & a
        return k

    def marks(self, before, after, area):
        """Pixels inside area that are black in after and were not in before."""
        new = (after & ~before).to_bytes(self.w * self.h, "big"); out = []
        x1, y1, x2, y2 = area
        for y in range(y1, y2 + 1):
            row = new[y * self.w + x1:y * self.w + x2 + 1]; i = row.find(b"\1")
            while i >= 0:
                out.append((x1 + i, y)); i = row.find(b"\1", i + 1)
        return out

    def home(self, cur):
        """Push the guest pointer into the top left corner, slowly, from wherever both sides think it is."""
        far = (self.w - 1, self.h - 1)
        self.glide(cur, far, WALK_STEP, WALK_GAP); self.glide(far, (0, 0), WALK_STEP, WALK_GAP)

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

    def glide(self, a, b, step, gap, mask=0):
        n = max(abs(b[0] - a[0]), abs(b[1] - a[1]), 1); k = 1 if step <= 0 else -(-n // step)
        for i in range(1, k + 1):
            self.ptr(a[0] + (b[0] - a[0]) * i // k, a[1] + (b[1] - a[1]) * i // k, mask)
            if i < k or step > 0: time.sleep(gap)


def moves(w, h, count, area=None):
    """A fixed list of (start, target) pairs: the same on every run, spread over the screen, small and large moves."""
    if area:
        return [((area[0] - 20 + s[0], area[1] - 20 + s[1]), (area[0] - 20 + t[0], area[1] - 20 + t[1]))
                for s, t in moves(area[2] - area[0] + 50, area[3] - area[1] + 60, count)]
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


HOLD = 0.1                              # seconds a button is held before the next event


def buttons(v, a):
    """Taps or drags inside a.area, read back from the marks they leave in a paint program."""
    area = a.area; mid = ((area[0] + area[2]) // 2, (area[1] + area[3]) // 2)
    print("label\tmode\tnumber\tstart_x\tstart_y\ttarget_x\ttarget_y\tdistance\tmark_pixels\tpress_x\tpress_y\trelease_x\trelease_y"
          "\tpress_error\trelease_error")
    res = []; nomark = 0
    v.ptr(v.w - 1, v.h - 1); time.sleep(WALK_GAP); cur = (v.w - 1, v.h - 1)
    v.glide(cur, (0, 0), WALK_STEP, WALK_GAP); cur = (0, 0)
    def letgo():
        nonlocal cur
        v.glide(cur, mid, WALK_STEP, WALK_GAP); cur = mid
        v.ptr(mid[0], mid[1], 4); time.sleep(HOLD); v.ptr(mid[0], mid[1], 0); time.sleep(HOLD)
    for i, (s, t) in enumerate(moves(v.w, v.h, a.count, area), 1):
        letgo(); v.home(cur); cur = (0, 0); time.sleep(0.3)
        before = v.dark()
        v.glide(cur, s, WALK_STEP, WALK_GAP); cur = s; time.sleep(0.2)
        if a.mode == "tap":
            if a.step > 0: v.glide(s, t, a.step, a.gap)
            v.ptr(t[0], t[1], 1); time.sleep(HOLD); v.ptr(t[0], t[1], 0)
        else:
            v.ptr(s[0], s[1], 1); time.sleep(HOLD)
            v.glide(s, t, a.step, a.gap, 1); time.sleep(HOLD if a.step <= 0 else 0)
            v.ptr(t[0], t[1], 0)
        cur = t; time.sleep(1.0)                 # time for a relay in between to finish delivering
        v.home(cur); cur = (0, 0); time.sleep(0.4)
        m = v.marks(before, v.dark(), area)
        dist = max(abs(t[0] - s[0]), abs(t[1] - s[1])); far = lambda p, q: max(abs(p[0] - q[0]), abs(p[1] - q[1]))
        row = "%s\t%s\t%d\t%d\t%d\t%d\t%d\t%d\t%d" % (a.label, a.mode, i, s[0], s[1], t[0], t[1], dist, len(m))
        if not m:
            nomark += 1; print(row + "\tnone\tnone\tnone\tnone\t\t")
        elif a.mode == "tap":
            p = min(m, key=lambda q: far(q, t)); wide = max(far(q, p) for q in m)
            res.append((far(p, t), 0 if wide <= 2 else wide, dist))
            print(row + "\t%d\t%d\t\t\t%d\t%s" % (p[0], p[1], far(p, t), "" if wide <= 2 else "mark is %d wide" % wide))
        else:
            p = min(m, key=lambda q: far(q, s)); r = min(m, key=lambda q: far(q, t))
            res.append((far(p, s), far(r, t), dist))
            print(row + "\t%d\t%d\t%d\t%d\t%d\t%d" % (p[0], p[1], r[0], r[1], far(p, s), far(r, t)))
        sys.stdout.flush()
    letgo(); v.home(cur)
    n = len(res)
    if a.mode == "tap":
        ok = sum(1 for e, wide, _ in res if e <= 1 and not wide)
        print("# taps: %d of %d left a dot within 1 pixel of the target. No mark at all: %d. Smeared into a line: %d. Largest error %d pixels."
              % (ok, a.count, nomark, sum(1 for _, wide, _ in res if wide), max([e for e, _, _ in res] or [0])))
    else:
        ok = sum(1 for e, f, _ in res if e <= 1 and f <= 1)
        print("# drags: %d of %d began and ended within 1 pixel of where asked. No mark at all: %d. Largest error at the press %d, at the release %d pixels."
              % (ok, a.count, nomark, max([e for e, _, _ in res] or [0]), max([f for _, f, _ in res] or [0])))


def main():
    ap = argparse.ArgumentParser(description="Measure where a guest's pointer lands when a VNC client moves it.")
    ap.add_argument("--port", type=int, required=True, help="VNC port on 127.0.0.1 (QEMU's display, or the relay)")
    ap.add_argument("--step", type=int, default=0, help="split each move into steps of at most this many pixels (0: one event)")
    ap.add_argument("--gap", type=float, default=0.035, help="seconds between those steps")
    ap.add_argument("--count", type=int, default=30, help="number of moves")
    ap.add_argument("--label", default="", help="text for the first column")
    ap.add_argument("--mode", choices=("move", "tap", "drag"), default="move", help="tap and drag press the left button: read the notes first")
    ap.add_argument("--area", help="x1,y1,x2,y2: for tap and drag, a rectangle well inside the white canvas of a paint program")
    a = ap.parse_args()
    v = Vnc(a.port)
    print("# screen %dx%d, port %d, mode %s, step %d, gap %g, %d moves" % (v.w, v.h, a.port, a.mode, a.step, a.gap, a.count))
    if a.mode != "move":
        try:
            a.area = tuple(int(n) for n in a.area.split(","))
            assert len(a.area) == 4 and 0 <= a.area[0] < a.area[2] - 80 < v.w and 0 <= a.area[1] < a.area[3] - 80 < v.h
        except (AttributeError, ValueError, AssertionError):
            sys.exit("--mode %s needs --area x1,y1,x2,y2 inside the canvas of a paint program in the guest" % a.mode)
        return buttons(v, a)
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
