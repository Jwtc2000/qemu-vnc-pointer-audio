#!/usr/bin/env python3
"""Pointer-smoothing relay in front of a QEMU guest's loopback VNC display.

Why: the guest has an ordinary (relative) PS/2 mouse. QEMU turns each VNC pointer position into "moved by dx, dy". Measured
on QEMU 11 (software emulation) with a Windows 95 guest: one such move takes effect for at most 127 pixels, and a move that
follows another within a few milliseconds is lost altogether. (QEMU sends the rest of a large move in further packets;
where those are lost, in the emulated controller or the guest's driver, was not determined.) A tap in a phone viewer is one big jump, and a finger drag is many moves
in quick succession, so the guest pointer ends up somewhere else ("two pointers drifting apart").

What it does: passes everything through untouched except the viewer's pointer messages, which it re-sends as steps of at
most STEP pixels, GAP seconds apart. Moves the viewer sends faster than that are merged (only the newest place counts); a
button press or release is never merged and always happens at its own place. Key presses keep their order relative to
pointer messages; requests for the picture are passed on at once. On a viewer's first pointer message the guest pointer is
pushed into the top left corner, so both sides start from the same known place (screens up to 1280 x 1024).

Limits: the display must have no VNC password (security type "None"). With any other type, or after a viewer message this
relay does not know, the connection is passed through unchanged and one line on standard error says so.
Listens on 127.0.0.1 only; connects to 127.0.0.1 only.

Environment: SMOOTH_LISTEN (default 5910), SMOOTH_TARGET (default 5911), SMOOTH_STEP (110), SMOOTH_GAP (0.035),
SMOOTH_MAX (viewers at once, 8).
"""
import collections, os, socket, struct, sys, threading, time

LISTEN = int(os.environ.get("SMOOTH_LISTEN", "5910"))
TARGET = int(os.environ.get("SMOOTH_TARGET", "5911"))
STEP = int(os.environ.get("SMOOTH_STEP", "110"))
GAP = float(os.environ.get("SMOOTH_GAP", "0.035"))
MAX = int(os.environ.get("SMOOTH_MAX", "8"))
HOME_FROM = (1279, 1023)      # far enough to reach the corner from anywhere on a screen up to 1280 x 1024
HANDSHAKE_TIMEOUT = 15        # seconds a viewer gets to finish the VNC greeting
CUT_MAX = 1 << 20             # clipboard text above this size ends the interpreting (QEMU's own limit is 1 MiB)
QUEUE_MAX = 2000              # waiting input messages per viewer before its reader pauses
slots = threading.BoundedSemaphore(max(MAX, 1))


def note(msg):
    sys.stderr.write("vnc_pointer_relay: %s\n" % msg); sys.stderr.flush()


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
    """One viewer connection. The reader (run) parses the viewer's messages; the sender thread delivers pointer and key
    messages in order, pacing the pointer; everything else is passed on by the reader at once."""

    def __init__(self, c, q):
        self.c, self.q = c, q
        self.wlock = threading.Lock()                 # one writer at a time on q
        self.cv = threading.Condition()
        self.items = collections.deque()              # ("p", mask, x, y, pure_move) or ("r", bytes)
        self.tail_mask = 0                            # buttons after everything queued so far
        self.busy = False; self.done = False
        self.pos = None; self.mask = 0; self.last = 0.0      # sender's view: guest pointer place, buttons, last send time

    def rd(self, n):
        b = bytearray()
        while len(b) < n:
            d = self.c.recv(min(n - len(b), 65536))
            if not d: raise EOFError
            b += d
        return bytes(b)

    def send(self, data):
        with self.wlock: self.q.sendall(data)

    # ---- queue (reader side)
    def put_pointer(self, mask, x, y):
        with self.cv:
            while len(self.items) >= QUEUE_MAX and not self.done: self.cv.wait()
            pure = mask == self.tail_mask             # buttons unchanged: a plain move
            last = self.items[-1] if self.items else None
            if pure and last and last[0] == "p" and last[4]:
                self.items[-1] = ("p", mask, x, y, True)          # newest place replaces the waiting plain move
            else:
                self.items.append(("p", mask, x, y, pure))
            self.tail_mask = mask
            self.cv.notify_all()

    def put_raw(self, data):
        with self.cv:
            while len(self.items) >= QUEUE_MAX and not self.done: self.cv.wait()
            self.items.append(("r", data)); self.cv.notify_all()

    def drain(self):
        with self.cv:
            while (self.items or self.busy) and not self.done: self.cv.wait()

    def finish(self):
        with self.cv:
            self.done = True; self.cv.notify_all()

    # ---- sender thread
    def sender(self):
        try:
            while True:
                with self.cv:
                    while not self.items and not self.done: self.cv.wait()
                    if self.done: return
                    it = self.items.popleft(); self.busy = True; self.cv.notify_all()
                if it[0] == "r": self.send(it[1])
                else: self.pointer(it[1], it[2], it[3])
                with self.cv:
                    self.busy = False; self.cv.notify_all()
        except OSError:
            pass
        finally:
            self.finish()

    def ptr(self, mask, x, y):
        wait = self.last + GAP - time.monotonic()
        if wait > 0: time.sleep(wait)
        self.send(struct.pack(">BBHH", 5, mask, x, y)); self.last = time.monotonic()

    def glide(self, mask, x, y):
        cx, cy = self.pos
        n = max(abs(x - cx), abs(y - cy), 1)
        k = -(-n // STEP)
        for i in range(1, k + 1):
            self.ptr(mask, cx + (x - cx) * i // k, cy + (y - cy) * i // k)
        self.pos = (x, y)

    def pointer(self, mask, x, y):
        if self.pos is None:                          # first pointer message: put the guest pointer in the corner
            self.ptr(0, *HOME_FROM); self.pos = HOME_FROM
            self.glide(0, 0, 0)
        moved = (x, y) != self.pos
        if moved: self.glide(self.mask, x, y)         # travel with the buttons as they were; the last step is (x, y)
        if mask != self.mask or not moved: self.ptr(mask, x, y)
        self.mask = mask

    # ---- reader
    def run(self):
        c, rd = self.c, self.rd
        c.settimeout(HANDSHAKE_TIMEOUT)
        v = rd(12); self.send(v)
        if v[:11] in (b"RFB 003.007", b"RFB 003.008"):
            t = rd(1); self.send(t)                   # the security type the viewer chose
            if t != b"\x01":
                c.settimeout(None)
                note("viewer chose security type %d, not 'None': passing through without smoothing" % t[0])
                return pipe(c, self.q)
        self.send(rd(1))                              # shared flag
        c.settimeout(None)
        threading.Thread(target=self.sender, daemon=True).start()
        rest = b""; why = ""
        while True:
            t = rd(1); k = t[0]
            if k == 5:
                mask, x, y = struct.unpack(">BHH", rd(5)); self.put_pointer(mask, x, y)
            elif k == 4: self.put_raw(t + rd(7))                              # key: keeps its place among pointer messages
            elif k == 3: self.send(t + rd(9))                                 # request for the picture
            elif k == 0: self.send(t + rd(19))
            elif k == 2:
                h = rd(3); self.send(t + h + rd(4 * struct.unpack(">H", h[1:])[0]))
            elif k == 6:
                h = rd(7); n = abs(struct.unpack(">i", h[3:])[0])
                if n > CUT_MAX:
                    rest = t + h; why = "clipboard text of %d bytes" % n; break
                self.put_raw(t + h + rd(n))                                   # ordered: a paste is this plus key presses
            elif k == 150: self.send(t + rd(9))                               # continuous updates on / off
            elif k == 248:
                h = rd(8); self.send(t + h + rd(h[7]))                        # client fence
            elif k == 251:
                h = rd(7); self.send(t + h + rd(16 * h[5]))                   # set desktop size
            elif k == 255:
                sub = rd(1)
                if sub[0] == 0: self.put_raw(t + sub + rd(10))                # QEMU extended key event
                elif sub[0] == 1:
                    op = rd(2); self.send(t + sub + op + (rd(6) if op == b"\0\2" else b""))    # QEMU audio on / off / format
                else:
                    rest = t + sub; why = "QEMU message 255/%d" % sub[0]; break
            else:
                rest = t; why = "message type %d" % k; break
        # a message this relay does not know: deliver what is waiting, then pass the rest through as it comes
        note("%s from the viewer is not understood: passing this connection through without smoothing from here" % why)
        self.drain(); self.finish()
        self.send(rest)
        pipe(c, self.q)


def serve(c):
    q = None; v = None
    try:
        try:
            q = socket.create_connection(("127.0.0.1", TARGET), 5)
        except OSError:
            return
        q.settimeout(None)
        for s in (c, q):
            s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
        threading.Thread(target=pipe, args=(q, c), daemon=True).start()
        v = Viewer(c, q)
        v.run()
    except (EOFError, OSError, struct.error):
        pass
    except Exception as e:                            # a bug: say so instead of dying silently
        note("connection ended by an unexpected error: %r" % (e,))
    finally:
        if v: v.finish()
        for s in (c, q):                # shutdown first: close alone leaves the other thread's recv, and the connection, alive
            if s is None: continue
            try: s.shutdown(socket.SHUT_RDWR)
            except OSError: pass
            try: s.close()
            except OSError: pass
        slots.release()


def main():
    if STEP < 1 or STEP > 127 or GAP < 0:
        sys.exit("vnc_pointer_relay: SMOOTH_STEP must be 1 to 127 and SMOOTH_GAP 0 or more")
    srv = socket.socket(); srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", LISTEN)); srv.listen(8)
    while True:
        try:
            c, _ = srv.accept()
        except OSError as e:
            note("accept failed: %s" % e); time.sleep(1); continue
        if not slots.acquire(blocking=False):
            note("more than %d viewers at once: connection refused" % MAX)
            c.close(); continue
        try:
            threading.Thread(target=serve, args=(c,), daemon=True).start()
        except RuntimeError as e:
            note("could not start a thread: %s" % e); c.close(); slots.release()


if __name__ == "__main__":
    main()
