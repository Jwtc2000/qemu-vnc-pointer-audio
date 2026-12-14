"""Tests for vnc_pointer_relay.py with a pretend viewer and a pretend display.

No QEMU is needed. Most tests use socket pairs: each side's bytes are written out in the test and
what arrives at the other side is compared. The tests of the greeting in turn use the pretend
display and viewer of fake_vnc.py instead, which like real ones say each part only after the
other side's part before it, so a relay that held a part back would be caught waiting.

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
from typing import Any, List, Sequence, Tuple
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, ".."))
import fake_vnc  # noqa: E402
import vnc_pointer_relay as relay  # noqa: E402

VERSION = b"RFB 003.008\n"
# A viewer's greeting: protocol version, security type "None", the "shared" flag.
HELLO = VERSION + b"\x01" + b"\x01"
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


def description(width: int = 640, height: int = 480) -> bytes:
    """A display's description of itself: its screen size, pixel format and name."""
    return struct.pack(">HH", width, height) + bytes(16) + struct.pack(">I", 4) + b"test"


# The display's side of the greeting that goes with HELLO: its version, one security type on
# offer ("None"), "accepted", and its description.
DISPLAY_HELLO = VERSION + b"\x01\x01" + bytes(4) + description()


def drain(sock: socket.socket, quiet: float = 0.2) -> bytes:
    """Everything that has arrived on a socket, until nothing more comes for quiet seconds."""
    sock.settimeout(quiet)
    received = b""
    try:
        while True:
            part = sock.recv(65536)
            if not part:
                break
            received += part
    except socket.timeout:
        pass
    return received


def both_ways(
    sent: bytes, display_says: bytes = DISPLAY_HELLO, wait: float = 0.6
) -> Tuple[bytes, bytes]:
    """Put a pretend viewer's and a pretend display's bytes through the relay.

    Returns what the display received and what the viewer received.
    """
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
    display.sendall(display_says)
    viewer.sendall(sent)
    time.sleep(wait)
    # By the time the display's side has gone quiet, the viewer's side has long arrived.
    received = (drain(display), drain(viewer, 0.05))
    for sock in (viewer, relay_viewer_side, relay_display_side, display):
        sock.close()
    return received


def through_relay(sent: bytes, wait: float = 0.6) -> bytes:
    """Feed bytes from a pretend viewer through the relay; return what the display received."""
    return both_ways(sent, wait=wait)[0]


def parse(received: bytes, hello: bytes = HELLO) -> List[tuple]:
    """Split what the display received after the viewer's greeting into messages.

    Returns ("p", buttons, x, y) for the pointer, ("k", down, symbol) for a key and ("u",) for a
    request for the picture.
    """
    assert received[:len(hello)] == hello, received[:len(hello)]
    messages = []
    at = len(hello)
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


def largest_step(pointers: Sequence[tuple], start: Tuple[int, int] = (0, 0)) -> int:
    """The longest distance, along either axis, from one pointer message to the next."""
    longest = 0
    x, y = start
    for _, _, next_x, next_y in pointers:
        longest = max(longest, abs(next_x - x), abs(next_y - y))
        x, y = next_x, next_y
    return longest


class Relay(unittest.TestCase):
    """What the display receives for what a viewer sends."""

    def test_homing_then_small_move_sent_once(self):
        pointers = after_homing(parse(through_relay(HELLO + pointer(0, 60, 60))))
        self.assertEqual(pointers, [("p", 0, 60, 60)])

    def test_big_jump_is_split(self):
        pointers = after_homing(parse(through_relay(HELLO + pointer(0, 600, 400))))
        self.assertEqual(pointers[-1], ("p", 0, 600, 400))
        self.assertGreater(len(pointers), 5)
        self.assertLessEqual(largest_step(pointers), STEP)

    def test_press_happens_at_its_own_place_when_moves_queue_behind_it(self):
        sent = HELLO + pointer(1, 100, 100) + pointer(1, 300, 300) + pointer(0, 300, 300)
        pointers = after_homing(parse(through_relay(sent)))
        first_with_button = next(message for message in pointers if message[1] == 1)
        self.assertEqual(first_with_button, ("p", 1, 100, 100))
        self.assertEqual(pointers[-1], ("p", 0, 300, 300))
        # The drag reaches its end with the button still held.
        self.assertIn(("p", 1, 300, 300), pointers)
        self.assertLessEqual(largest_step(pointers), STEP)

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


class Greeting(unittest.TestCase):
    """The greeting, with each side's bytes written out: what is passed on, and what follows."""

    def assert_jump_was_split(self, to_display: bytes, hello: bytes) -> None:
        """Fail unless the jump to 600, 400 after the greeting arrived as small steps."""
        pointers = after_homing(parse(to_display, hello))
        self.assertEqual(pointers[-1], ("p", 0, 600, 400))
        self.assertGreater(len(pointers), 5)

    def assert_passed_through(self, sent: bytes, display_says: bytes, why: str) -> None:
        """Fail unless both sides' bytes arrive unchanged and the relay says why."""
        with mock.patch.object(relay, "note") as note:
            to_display, to_viewer = both_ways(sent, display_says)
        self.assertEqual(to_display, sent)
        self.assertEqual(to_viewer, display_says)
        self.assertEqual(note.call_count, 1)
        self.assertIn(why, note.call_args[0][0])

    def test_what_the_display_says_reaches_the_viewer_unchanged(self):
        to_display, to_viewer = both_ways(HELLO + pointer(0, 600, 400))
        self.assertEqual(to_viewer, DISPLAY_HELLO)
        self.assert_jump_was_split(to_display, HELLO)

    def test_password_greeting_is_passed_on_and_then_smoothed(self):
        challenge, reply = bytes(range(16)), bytes(range(100, 116))
        display_says = VERSION + b"\x01\x02" + challenge + bytes(4) + description()
        hello = VERSION + b"\x02" + reply + b"\x01"
        to_display, to_viewer = both_ways(hello + pointer(0, 600, 400), display_says)
        self.assertEqual(to_viewer, display_says)
        self.assert_jump_was_split(to_display, hello)

    def test_older_protocol_versions_are_smoothed(self):
        # In 3.7 the display does not say "accepted" when there is no password. In 3.3 it also
        # names the security type itself, in four bytes, and the viewer picks nothing.
        cases = (
            (b"RFB 003.007\n" + b"\x01" + b"\x01", VERSION + b"\x01\x01" + description()),
            (b"RFB 003.003\n" + b"\x01", VERSION + bytes([0, 0, 0, 1]) + description()),
        )
        for hello, display_says in cases:
            with self.subTest(version=hello[:11]):
                to_display, to_viewer = both_ways(hello + pointer(0, 600, 400), display_says)
                self.assertEqual(to_viewer, display_says)
                self.assert_jump_was_split(to_display, hello)

    def test_refused_password_is_passed_on_and_ends_the_smoothing(self):
        reason = b"that is not the password"
        refusal = struct.pack(">II", 1, len(reason)) + reason
        display_says = VERSION + b"\x01\x02" + bytes(16) + refusal
        sent = VERSION + b"\x02" + bytes(range(16))
        self.assert_passed_through(sent, display_says, "turned the viewer away")

    def test_other_security_type_passes_through_unchanged(self):
        # Type 19 wraps the connection in TLS: what follows is not for the relay to read.
        display_says = VERSION + b"\x02\x13\x02" + b"the display's side of a TLS greeting"
        sent = VERSION + b"\x13" + b"the viewer's side of it" + pointer(0, 600, 400)
        self.assert_passed_through(sent, display_says, "security type 19")

    def test_security_type_not_on_offer_passes_through_unchanged(self):
        display_says = VERSION + b"\x01\x02" + bytes(4) + b"whatever the display makes of it"
        self.assert_passed_through(HELLO + pointer(0, 600, 400), display_says, "not on offer")

    def test_other_protocol_version_passes_through_unchanged(self):
        sent = b"RFB 003.889\n" + b"anything at all" + pointer(0, 600, 400)
        self.assert_passed_through(sent, VERSION + b"anything back", "protocol version")

    def test_display_that_refuses_everyone_passes_through_unchanged(self):
        reason = b"too many viewers"
        display_says = VERSION + b"\x00" + struct.pack(">I", len(reason)) + reason
        self.assert_passed_through(VERSION, display_says, "refused the connection")

    def test_push_into_the_corner_is_as_long_as_the_screen(self):
        # Never shorter than 1280 x 1024, and longer where the display reports a larger screen.
        cases = (
            ((640, 480), (1279, 1023)),
            ((1280, 1024), (1279, 1023)),
            ((1600, 900), (1599, 1023)),
            ((1920, 1200), (1919, 1199)),
            ((3840, 2160), (3839, 2159)),
        )
        for screen, start in cases:
            with self.subTest(screen=screen):
                display_says = VERSION + b"\x01\x01" + bytes(4) + description(*screen)
                to_display = both_ways(HELLO + pointer(0, 60, 60), display_says)[0]
                pointers = [message for message in parse(to_display) if message[0] == "p"]
                self.assertEqual(pointers[0], ("p", 0) + start)
                corner = pointers.index(("p", 0, 0, 0))
                self.assertLessEqual(largest_step(pointers[1:corner + 1], start), STEP)
                self.assertEqual(pointers[corner + 1:], [("p", 0, 60, 60)])


class GreetingInTurn(unittest.TestCase):
    """The relay between a pretend viewer and a pretend display that wait for each other."""

    @classmethod
    def setUpClass(cls):
        cls.saved_target = relay.TARGET
        cls.listener = socket.socket()
        cls.listener.bind(("127.0.0.1", 0))
        cls.listener.listen(8)
        cls.port = cls.listener.getsockname()[1]
        threading.Thread(target=relay.accept_viewers, args=(cls.listener,), daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        # The listener stays open: the relay's accept loop has no way to be told to stop.
        relay.TARGET = cls.saved_target

    def guest(self, **options: Any) -> fake_vnc.FakeDisplay:
        """A pretend guest with a 127-pixel mouse, with the relay pointed at it."""
        display = fake_vnc.FakeDisplay(limit=127, **options)
        self.addCleanup(display.close)
        relay.TARGET = display.port
        return display

    def assert_arrow_reaches(
        self, display: fake_vnc.FakeDisplay, viewer: socket.socket, x: int, y: int
    ) -> None:
        """Send one jump to x, y as the viewer; fail unless the guest's arrow ends up there."""
        self.addCleanup(viewer.close)
        viewer.sendall(pointer(0, x, y))
        deadline = time.monotonic() + 3
        while display.arrow != (x, y) and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertEqual(display.arrow, (x, y))

    def test_every_version_with_and_without_password(self):
        for version in (b"RFB 003.003\n", b"RFB 003.007\n", b"RFB 003.008\n"):
            for password in (None, b"secret"):
                with self.subTest(version=version[:11], password=password):
                    display = self.guest(width=640, height=480, password=password)
                    viewer = fake_vnc.greet(self.port, version, password or b"")
                    self.assert_arrow_reaches(display, viewer, 600, 400)

    def test_wrong_password_is_turned_away_and_the_next_viewer_gets_in(self):
        display = self.guest(width=640, height=480, password=b"secret")
        with mock.patch.object(relay, "note"):
            for version in (b"RFB 003.003\n", b"RFB 003.007\n", b"RFB 003.008\n"):
                with self.subTest(version=version[:11]):
                    with self.assertRaises(fake_vnc.Refused):
                        fake_vnc.greet(self.port, version, b"wrong")
        viewer = fake_vnc.greet(self.port, VERSION, b"secret")
        self.assert_arrow_reaches(display, viewer, 600, 400)

    def test_screen_larger_than_1280x1024_with_the_arrow_in_the_far_corner(self):
        display = self.guest(width=1920, height=1200)
        display.arrow = (1919, 1199)
        viewer = fake_vnc.greet(self.port)
        self.assert_arrow_reaches(display, viewer, 1500, 900)

    def test_without_the_relay_the_same_jump_falls_short(self):
        # The check on the checks above: straight to the pretend guest, the arrow does not arrive.
        display = self.guest(width=640, height=480)
        viewer = fake_vnc.greet(display.port)
        self.addCleanup(viewer.close)
        viewer.sendall(pointer(0, 0, 0) + pointer(0, 600, 400))
        time.sleep(0.3)
        self.assertNotEqual(display.arrow, (600, 400))


if __name__ == "__main__":
    unittest.main()
