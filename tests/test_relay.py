#!/usr/bin/env python3
"""Tests for vnc_pointer_relay.py with a pretend viewer and a pretend display (socket pairs, no QEMU needed).

    python3 -m unittest discover -s tests -v
"""
import os, socket, struct, sys, threading, time, unittest

os.environ.update(SMOOTH_STEP="110", SMOOTH_GAP="0.002")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import vnc_pointer_relay as R

HELLO = b"RFB 003.008\n" + b"\x01" + b"\x01"          # version, security type None, shared flag
P = lambda mask, x, y: struct.pack(">BBHH", 5, mask, x, y)
KEY = lambda down, sym: struct.pack(">BBxxI", 4, down, sym)
FBREQ = struct.pack(">BBHHHH", 3, 1, 0, 0, 640, 480)


def run(viewer_bytes, wait=0.6, pieces=None):
    """Feed bytes from a pretend viewer through the relay; return what the pretend display received."""
    cv, cr = socket.socketpair(); qr, qs = socket.socketpair()
    v = R.Viewer(cr, qr)
    def go():
        try: v.run()
        except (EOFError, OSError): pass
        finally: v.finish()
    threading.Thread(target=go, daemon=True).start()
    for piece in (pieces or [viewer_bytes]):
        cv.sendall(piece); time.sleep(0.01)
    time.sleep(wait)
    qs.settimeout(0.2); got = b""
    try:
        while True:
            d = qs.recv(65536)
            if not d: break
            got += d
    except socket.timeout:
        pass
    for s in (cv, cr, qr, qs): s.close()
    return got


def parse(got):
    """Split the display's bytes (after the greeting) into ('p', mask, x, y), ('k', down, sym), ('f',) tuples."""
    assert got[:14] == HELLO, got[:14]
    out = []; i = 14
    while i < len(got):
        k = got[i]
        if k == 5: out.append(("p",) + struct.unpack(">BHH", got[i + 1:i + 6])); i += 6
        elif k == 4: out.append(("k", got[i + 1], struct.unpack(">I", got[i + 4:i + 8])[0])); i += 8
        elif k == 3: out.append(("f",)); i += 10
        else: raise AssertionError("unexpected type %d at %d" % (k, i))
    return out


def after_homing(msgs):
    """Pointer messages after the push into the corner (which ends at 0,0 with no button)."""
    ptr = [m for m in msgs if m[0] == "p"]
    return ptr[ptr.index(("p", 0, 0, 0)) + 1:]


class Relay(unittest.TestCase):
    def steps_ok(self, ptr, start=(0, 0)):
        x, y = start
        for _, _, nx, ny in ptr:
            self.assertLessEqual(abs(nx - x), 110); self.assertLessEqual(abs(ny - y), 110); x, y = nx, ny

    def test_homing_then_small_move_sent_once(self):
        ptr = after_homing(parse(run(HELLO + P(0, 60, 60))))
        self.assertEqual(ptr, [("p", 0, 60, 60)])

    def test_big_jump_is_split(self):
        ptr = after_homing(parse(run(HELLO + P(0, 600, 400))))
        self.assertEqual(ptr[-1], ("p", 0, 600, 400)); self.assertGreater(len(ptr), 5); self.steps_ok(ptr)

    def test_press_happens_at_its_own_place_when_moves_queue_behind_it(self):
        ptr = after_homing(parse(run(HELLO + P(1, 100, 100) + P(1, 300, 300) + P(0, 300, 300))))
        first_down = next(m for m in ptr if m[1] == 1)
        self.assertEqual(first_down, ("p", 1, 100, 100))
        self.assertEqual(ptr[-1], ("p", 0, 300, 300))
        self.assertIn(("p", 1, 300, 300), ptr)                    # the drag reaches its end with the button held
        self.steps_ok(ptr)

    def test_click_then_move_is_not_a_drag(self):
        ptr = after_homing(parse(run(HELLO + P(1, 100, 100) + P(0, 100, 100) + P(0, 300, 300))))
        self.assertEqual([m for m in ptr if m[1] == 1], [("p", 1, 100, 100)])
        self.assertEqual(ptr[-1], ("p", 0, 300, 300))

    def test_rapid_plain_moves_are_merged(self):
        moves = b"".join(P(0, 10 + i, 10) for i in range(200))
        ptr = after_homing(parse(run(HELLO + P(0, 10, 10) + moves)))
        self.assertEqual(ptr[-1], ("p", 0, 209, 10)); self.assertLess(len(ptr), 60)

    def test_wheel_ticks_all_arrive(self):
        ticks = b"".join(P(8, 50, 50) + P(0, 50, 50) for _ in range(5))
        ptr = after_homing(parse(run(HELLO + P(0, 50, 50) + ticks)))
        self.assertEqual(sum(1 for m in ptr if m[1] == 8), 5)

    def test_keys_keep_their_order_around_a_click(self):
        msgs = parse(run(HELLO + P(0, 20, 20) + KEY(1, 0xFFE1) + P(1, 500, 400) + P(0, 500, 400) + KEY(0, 0xFFE1)))
        kinds = [m for m in msgs if m[0] == "k" or (m[0] == "p" and m[1] == 1)]
        self.assertEqual(kinds, [("k", 1, 0xFFE1), ("p", 1, 500, 400), ("k", 0, 0xFFE1)])

    def test_picture_requests_do_not_wait_for_the_pointer(self):
        msgs = parse(run(HELLO + P(0, 600, 400) + FBREQ))
        self.assertLess(msgs.index(("f",)), msgs.index(("p", 0, 600, 400)))

    def test_unknown_message_passes_through_unchanged(self):
        tail = bytes([99]) + b"anything at all" + P(0, 600, 400)
        got = run(HELLO + tail)
        self.assertTrue(got.endswith(tail))

    def test_password_display_passes_through_unchanged(self):
        blob = b"RFB 003.008\n" + b"\x02" + bytes(range(16)) + b"\x01" + P(0, 600, 400)
        self.assertEqual(run(blob), blob)

    def test_known_extension_messages_keep_smoothing(self):
        setsize = struct.pack(">BxHHBx", 251, 800, 600, 1) + bytes(16)
        fence = struct.pack(">BxxxIB", 248, 0, 3) + b"abc"
        cont = struct.pack(">BBHHHH", 150, 1, 0, 0, 640, 480)
        got = run(HELLO + setsize + fence + cont + P(0, 600, 400))
        body = got[14:]
        for m in (setsize, fence, cont): self.assertIn(m, body)
        self.assertGreater(body.count(b"\x05\x00"), 5)            # the jump was still split into steps


if __name__ == "__main__":
    unittest.main()
