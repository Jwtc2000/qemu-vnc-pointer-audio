"""Tests for vnc_pointer_relay.py with a pretend viewer and a pretend display.

Both are socket pairs, so no QEMU is needed:

    python3 -m unittest discover -s tests -v
"""
from __future__ import annotations

import os
import socket
import struct
import sys
import threading
import time
import unittest
from typing import List, Sequence, Tuple

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import vnc_pointer_relay as relay  # noqa: E402

# A viewer's greeting: protocol version, security type "None", the "shared" flag.
HELLO = b"RFB 003.008\n" + b"\x01" + b"\x01"
UPDATE_REQUEST = struct.pack(">BBHHHH", 3, 1, 0, 0, 640, 480)
SHIFT = 0xFFE1
STEP = 110

saved_settings = {}


def setUpModule() -> None:
    """Use the usual step and a short gap, so that the tests are quick."""
    saved_settings.update(STEP=relay.STEP, GAP=relay.GAP)
    relay.STEP = STEP
    relay.GAP = 0.002


def tearDownModule() -> None:
    """Put the relay's settings back for the other test modules."""
    relay.STEP = saved_settings["STEP"]
    relay.GAP = saved_settings["GAP"]


def pointer(buttons: int, x: int, y: int) -> bytes:
    """A pointer message as a viewer sends it."""
    return struct.pack(">BBHH", 5, buttons, x, y)


def key(down: int, symbol: int) -> bytes:
    """A key message as a viewer sends it."""
    return struct.pack(">BBxxI", 4, down, symbol)


def through_relay(sent: bytes, wait: float = 0.6) -> bytes:
    """Feed bytes from a pretend viewer through the relay; return what the display received."""
    viewer, relay_viewer_side = socket.socketpair()
    relay_display_side, display = socket.socketpair()
    session = relay.Viewer(relay_viewer_side, relay_display_side)

    def read_viewer() -> None:
        """Run the relay's reader until the pretend viewer is closed."""
        try:
            session.run()
        except (EOFError, OSError):
            pass
        finally:
            session.finish()

    threading.Thread(target=read_viewer, daemon=True).start()
    viewer.sendall(sent)
    time.sleep(wait)
    display.settimeout(0.2)
    received = b""
    try:
        while True:
            part = display.recv(65536)
            if not part:
                break
            received += part
    except socket.timeout:
        pass
    for sock in (viewer, relay_viewer_side, relay_display_side, display):
        sock.close()
    return received


def parse(received: bytes) -> List[tuple]:
    """Split what the display received after the greeting into messages.

    Returns ("p", buttons, x, y) for the pointer, ("k", down, symbol) for a key and ("u",) for a
    request for the picture.
    """
    assert received[:len(HELLO)] == HELLO, received[:len(HELLO)]
    messages = []
    at = len(HELLO)
    while at < len(received):
        kind = received[at]
        if kind == 5:
            messages.append(("p",) + struct.unpack(">BHH", received[at + 1:at + 6]))
            at += 6
        elif kind == 4:
            down = received[at + 1]
            symbol = struct.unpack(">I", received[at + 4:at + 8])[0]
            messages.append(("k", down, symbol))
            at += 8
        elif kind == 3:
            messages.append(("u",))
            at += 10
        else:
            raise AssertionError("unexpected message type %d at byte %d" % (kind, at))
    return messages


def after_homing(messages: Sequence[tuple]) -> List[tuple]:
    """The pointer messages after the push into the corner, which ends at 0,0 with no button."""
    pointers = [message for message in messages if message[0] == "p"]
    return pointers[pointers.index(("p", 0, 0, 0)) + 1:]


class Relay(unittest.TestCase):
    """What the display receives for what a viewer sends."""

    def assert_small_steps(self, pointers: Sequence[tuple], start: Tuple[int, int] = (0, 0)):
        """Fail unless every pointer message is at most one step from the one before."""
        x, y = start
        for _, _, next_x, next_y in pointers:
            self.assertLessEqual(abs(next_x - x), STEP)
            self.assertLessEqual(abs(next_y - y), STEP)
            x, y = next_x, next_y

    def test_homing_then_small_move_sent_once(self):
        pointers = after_homing(parse(through_relay(HELLO + pointer(0, 60, 60))))
        self.assertEqual(pointers, [("p", 0, 60, 60)])

    def test_big_jump_is_split(self):
        pointers = after_homing(parse(through_relay(HELLO + pointer(0, 600, 400))))
        self.assertEqual(pointers[-1], ("p", 0, 600, 400))
        self.assertGreater(len(pointers), 5)
        self.assert_small_steps(pointers)

    def test_press_happens_at_its_own_place_when_moves_queue_behind_it(self):
        sent = HELLO + pointer(1, 100, 100) + pointer(1, 300, 300) + pointer(0, 300, 300)
        pointers = after_homing(parse(through_relay(sent)))
        first_with_button = next(message for message in pointers if message[1] == 1)
        self.assertEqual(first_with_button, ("p", 1, 100, 100))
        self.assertEqual(pointers[-1], ("p", 0, 300, 300))
        # The drag reaches its end with the button still held.
        self.assertIn(("p", 1, 300, 300), pointers)
        self.assert_small_steps(pointers)

    def test_click_then_move_is_not_a_drag(self):
        sent = HELLO + pointer(1, 100, 100) + pointer(0, 100, 100) + pointer(0, 300, 300)
        pointers = after_homing(parse(through_relay(sent)))
        with_button = [message for message in pointers if message[1] == 1]
        self.assertEqual(with_button, [("p", 1, 100, 100)])
        self.assertEqual(pointers[-1], ("p", 0, 300, 300))

    def test_rapid_plain_moves_are_merged(self):
        moves = b"".join(pointer(0, 10 + i, 10) for i in range(200))
        pointers = after_homing(parse(through_relay(HELLO + pointer(0, 10, 10) + moves)))
        self.assertEqual(pointers[-1], ("p", 0, 209, 10))
        self.assertLess(len(pointers), 60)

    def test_wheel_ticks_all_arrive(self):
        ticks = b"".join(pointer(8, 50, 50) + pointer(0, 50, 50) for _ in range(5))
        pointers = after_homing(parse(through_relay(HELLO + pointer(0, 50, 50) + ticks)))
        self.assertEqual(sum(1 for message in pointers if message[1] == 8), 5)

    def test_keys_keep_their_order_around_a_click(self):
        sent = (
            HELLO
            + pointer(0, 20, 20)
            + key(1, SHIFT)
            + pointer(1, 500, 400)
            + pointer(0, 500, 400)
            + key(0, SHIFT)
        )
        messages = parse(through_relay(sent))
        keys_and_presses = [
            message for message in messages
            if message[0] == "k" or (message[0] == "p" and message[1] == 1)
        ]
        self.assertEqual(keys_and_presses, [("k", 1, SHIFT), ("p", 1, 500, 400), ("k", 0, SHIFT)])

    def test_picture_requests_do_not_wait_for_the_pointer(self):
        messages = parse(through_relay(HELLO + pointer(0, 600, 400) + UPDATE_REQUEST))
        self.assertLess(messages.index(("u",)), messages.index(("p", 0, 600, 400)))

    def test_unknown_message_passes_through_unchanged(self):
        tail = bytes([99]) + b"anything at all" + pointer(0, 600, 400)
        self.assertTrue(through_relay(HELLO + tail).endswith(tail))

    def test_password_display_passes_through_unchanged(self):
        # Security type 2 (a password), then bytes the relay must not try to understand.
        sent = b"RFB 003.008\n" + b"\x02" + bytes(range(16)) + b"\x01" + pointer(0, 600, 400)
        self.assertEqual(through_relay(sent), sent)

    def test_known_extension_messages_keep_smoothing(self):
        set_desktop_size = struct.pack(">BxHHBx", 251, 800, 600, 1) + bytes(16)
        fence = struct.pack(">BxxxIB", 248, 0, 3) + b"abc"
        continuous_updates = struct.pack(">BBHHHH", 150, 1, 0, 0, 640, 480)
        extensions = (set_desktop_size, fence, continuous_updates)
        received = through_relay(HELLO + b"".join(extensions) + pointer(0, 600, 400))
        body = received[len(HELLO):]
        for message in extensions:
            self.assertIn(message, body)
        # The jump was still split into steps: several pointer messages without a button.
        self.assertGreater(body.count(b"\x05\x00"), 5)


if __name__ == "__main__":
    unittest.main()
