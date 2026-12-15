"""Tests for tools/measure_pointer.py against a pretend guest (fake_vnc.py), and one test of the
measurement tool, the relay and the pretend guest all working together.

    python3 -m unittest discover -s tests -v
"""
from __future__ import annotations

import contextlib
import io
import os
import socket
import sys
import threading
import time
import unittest
from typing import List
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, ".."))
sys.path.insert(0, os.path.join(HERE, "..", "tools"))
import measure_pointer  # noqa: E402
import vnc_pointer_relay as relay  # noqa: E402
from fake_vnc import FakeDisplay  # noqa: E402

COUNT = 8
# A rectangle of the pretend screen for taps and drags.
AREA = "60,60,580,420"


def measure(port: int, *options: str, waits: float = 0.0) -> str:
    """Run the tool against a port and return what it printed.

    waits is the share of each of its pauses that is really waited: none against the pretend
    guest directly, which answers in order; a little through the relay, which works on a thread.
    """

    def shortened(seconds: float) -> None:
        """Stand in for the tool's pause()."""
        if waits:
            time.sleep(seconds * waits)

    printed = io.StringIO()
    arguments = ["--port", str(port), "--count", str(COUNT)] + list(options)
    with mock.patch.object(measure_pointer, "pause", shortened):
        with contextlib.redirect_stdout(printed):
            measure_pointer.main(arguments)
    return printed.getvalue()


def rows(printed: str) -> List[List[str]]:
    """The result lines of the tool's output, split into fields (no header, no summary)."""
    lines = [line for line in printed.splitlines() if not line.startswith(("#", "label"))]
    return [line.split("\t") for line in lines]


def summary(printed: str) -> str:
    """The summary lines of the tool's output."""
    return "\n".join(line for line in printed.splitlines()[1:] if line.startswith("#"))


def clamp(value: int) -> int:
    """What a relative mouse limited to 127 per message makes of a movement."""
    return max(-127, min(127, value))


class PlainMoves(unittest.TestCase):
    """Moves without a button, read back from where the arrow is."""

    def test_a_guest_without_the_limit_lands_every_move(self):
        display = FakeDisplay(640, 480)
        printed = measure(display.port)
        display.close()
        self.assertIn("On target (error 0): %d." % COUNT, summary(printed))

    def test_the_limit_shows_as_exactly_127_pixels_per_axis(self):
        display = FakeDisplay(640, 480, limit=127)
        printed = measure(display.port)
        display.close()
        long_moves = 0
        for row in rows(printed):
            start_x, start_y, target_x, target_y, _, found_x, found_y, landed_x, landed_y = (
                int(field) for field in row[2:11]
            )
            self.assertEqual(landed_x - found_x, clamp(target_x - start_x))
            self.assertEqual(landed_y - found_y, clamp(target_y - start_y))
            long_moves += max(abs(target_x - start_x), abs(target_y - start_y)) > 127
        self.assertGreater(long_moves, 0)
        self.assertIn("Longer moves: 0 on target of %d." % long_moves, summary(printed))

    def test_small_steps_get_past_the_limit(self):
        display = FakeDisplay(640, 480, limit=127)
        printed = measure(display.port, "--step", "110")
        display.close()
        self.assertIn("On target (error 0): %d." % COUNT, summary(printed))

    def test_a_picture_without_an_arrow_is_reported_as_unread(self):
        display = FakeDisplay(640, 480, show_arrow=False)
        look_for_the_arrow = measure_pointer.Vnc.settled
        # Give up looking after a moment, not after the usual four seconds per move.
        with mock.patch.object(
            measure_pointer.Vnc, "settled", lambda vnc: look_for_the_arrow(vnc, 0.05)
        ):
            printed = measure(display.port)
        display.close()
        self.assertIn("no move could be read (%d unread)" % COUNT, summary(printed))
        self.assertEqual([row[7:11] for row in rows(printed)], [["unread"] * 4] * COUNT)


class TapsAndDrags(unittest.TestCase):
    """Presses of the left button, read back from the marks they leave."""

    def test_a_tap_sent_as_one_jump_draws_a_line_on_a_limited_guest(self):
        display = FakeDisplay(640, 480, limit=127)
        printed = measure(display.port, "--mode", "tap", "--area", AREA)
        display.close()
        self.assertIn("# taps: 0 of %d left a dot" % COUNT, summary(printed))
        self.assertIn("Smeared into a line: %d." % COUNT, summary(printed))

    def test_a_tap_after_small_steps_leaves_a_dot_at_the_target(self):
        display = FakeDisplay(640, 480, limit=127)
        printed = measure(display.port, "--mode", "tap", "--area", AREA, "--step", "110")
        display.close()
        self.assertIn("# taps: %d of %d left a dot" % (COUNT, COUNT), summary(printed))
        self.assertIn("Largest error 0 pixels.", summary(printed))

    def test_a_drag_in_small_steps_begins_and_ends_where_asked(self):
        display = FakeDisplay(640, 480, limit=127)
        printed = measure(display.port, "--mode", "drag", "--area", AREA, "--step", "110")
        display.close()
        self.assertIn("# drags: %d of %d began and ended" % (COUNT, COUNT), summary(printed))

    def test_a_drag_sent_as_one_jump_begins_right_and_ends_short_on_a_limited_guest(self):
        display = FakeDisplay(640, 480, limit=127)
        printed = measure(display.port, "--mode", "drag", "--area", AREA)
        display.close()
        self.assertIn("Largest error at the press 0,", summary(printed))
        self.assertNotIn("at the release 0 pixels", summary(printed))

    def test_quick_taps_sent_as_jumps_draw_lines_on_a_limited_guest(self):
        display = FakeDisplay(640, 480, limit=127)
        printed = measure(display.port, "--mode", "quick", "--area", AREA, "--count", "20")
        display.close()
        # Every tap is a drag from the wrong place: few points get their dot, and then only
        # because a line happens to cross them.
        self.assertNotIn("20 of 20 left a dot", summary(printed))
        self.assertNotIn("anywhere else in the area: 0.", summary(printed))
        self.assertIn("no", [row[5] for row in rows(printed)])

    def test_more_quick_taps_than_fit_are_refused(self):
        display = FakeDisplay(640, 480)
        with self.assertRaises(SystemExit):
            measure(display.port, "--mode", "quick", "--area", "60,60,160,160")
        display.close()

    def test_no_quick_tap_goes_where_the_pointer_is_parked(self):
        parked = (620, 440)
        whole_screen = (90, 70, 639, 479)
        self.assertIn(parked, measure_pointer.quick_places(whole_screen, 350))
        places = measure_pointer.quick_places(whole_screen, 350, parked)
        self.assertEqual(len(places), 350)
        under = [
            place for place in places
            if abs(place[0] - parked[0]) < 32 and abs(place[1] - parked[1]) < 32
        ]
        self.assertEqual(under, [])
        # An area that keeps clear of that place gets the same taps as before.
        recorded = (90, 70, 590, 330)
        self.assertEqual(
            measure_pointer.quick_places(recorded, 100, parked),
            measure_pointer.quick_places(recorded, 100),
        )

    def test_an_area_off_the_screen_is_refused(self):
        display = FakeDisplay(640, 480)
        with self.assertRaises(SystemExit):
            measure(display.port, "--mode", "tap", "--area", "60,60,700,420")
        display.close()


class ThroughTheRelay(unittest.TestCase):
    """The tool, the relay and a limited pretend guest together: what the README measures."""

    @classmethod
    def setUpClass(cls):
        cls.saved = (relay.TARGET, relay.STEP, relay.GAP)
        relay.STEP = 110
        # The pretend guest loses nothing to timing, so the relay need not wait between steps.
        relay.GAP = 0.0
        cls.listener = socket.socket()
        cls.listener.bind(("127.0.0.1", 0))
        cls.listener.listen(8)
        cls.port = cls.listener.getsockname()[1]
        threading.Thread(target=relay.accept_viewers, args=(cls.listener,), daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        # The listener stays open: the relay's accept loop has no way to be told to stop.
        relay.TARGET, relay.STEP, relay.GAP = cls.saved

    def setUp(self):
        self.display = FakeDisplay(640, 480, limit=127)
        relay.TARGET = self.display.port

    def tearDown(self):
        self.display.close()

    def measure(self, *options: str) -> str:
        """Run the tool through the relay, with a fifth of its usual waits and five moves."""
        return measure(self.port, "--count", "5", *options, waits=0.2)

    def test_moves_land_on_target(self):
        printed = self.measure()
        self.assertIn("On target (error 0): 5.", summary(printed))
        self.assertIn("Longer moves: ", summary(printed))
        self.assertNotIn("Longer moves: 0 on target of 0.", summary(printed))

    def test_taps_leave_dots_at_the_target(self):
        printed = self.measure("--mode", "tap", "--area", AREA)
        self.assertIn("# taps: 5 of 5 left a dot", summary(printed))

    def test_drags_begin_and_end_where_asked(self):
        printed = self.measure("--mode", "drag", "--area", AREA)
        self.assertIn("# drags: 5 of 5 began and ended", summary(printed))

    def test_quick_taps_all_leave_their_dot(self):
        printed = self.measure(
            "--mode", "quick", "--area", AREA, "--count", "30", "--hold", "0.01", "--every", "0"
        )
        self.assertIn("30 of 30 left a dot on the pixel asked for. No dot there: 0. "
                      "New black pixels anywhere else in the area: 0.", summary(printed))
        self.assertEqual([row[5] for row in rows(printed)], ["yes"] * 30)


if __name__ == "__main__":
    unittest.main()
