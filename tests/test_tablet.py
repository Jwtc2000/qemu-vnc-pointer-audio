"""Tests for the relay's tablet mode with a pretend viewer, display and guest. No QEMU is needed.

The pretend guest (fake_tablet_guest.py) has a tablet driver that behaves as Wacom's Windows 95
driver was seen to behave on a real guest. The places on the tablet that the tests expect for
four places on a 640x480 screen follow from the part of the tablet that driver was measured to
spread over the screen; with it, 60 of 60 jumps on the real guest landed on the pixel asked for.

    python3 -m unittest discover -s tests -v
"""
from __future__ import annotations

import os
import shutil
import socket
import stat
import sys
import tempfile
import threading
import time
import unittest
from typing import Callable, List, Optional, Tuple
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, ".."))
import fake_vnc  # noqa: E402
import test_measure_pointer as measuring  # noqa: E402
import test_relay as base  # noqa: E402
import vnc_pointer_relay as relay  # noqa: E402
from fake_tablet_guest import AREA, FakeTabletGuest, listening, read_report  # noqa: E402

SCREEN = (640, 480)
# Pixels of a 640x480 screen and where on the tablet the measured area puts them.
CORNER, FAR_CORNER, MIDDLE, ELSEWHERE = (0, 0), (639, 479), (320, 240), (200, 100)
ON_TABLET = {
    CORNER: (172, 170), FAR_CORNER: (4869, 3609), MIDDLE: (2524, 1893), ELSEWHERE: (1642, 888),
}
HOVER, TIP, SIDE = (False, False), (True, False), (False, True)

saved_settings = {}


def setUpModule() -> None:
    """Use short waits, so that the tests are quick."""
    saved_settings.update(STEP=relay.STEP, GAP=relay.GAP, PATIENCE=relay.TABLET_PATIENCE)
    relay.STEP = 110
    relay.GAP = 0.002
    relay.TABLET_PATIENCE = 0.3


def tearDownModule() -> None:
    """Put the relay's settings back for the other test modules."""
    relay.STEP = saved_settings["STEP"]
    relay.GAP = saved_settings["GAP"]
    relay.TABLET_PATIENCE = saved_settings["PATIENCE"]


def wait_until(condition: Callable[[], bool], within: float = 2.0) -> bool:
    """Wait until a condition holds; False if it still does not when the time is up."""
    deadline = time.monotonic() + within
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.005)
    return condition()


def hang_up(guest: FakeTabletGuest, tablet: relay.Tablet) -> None:
    """Close a pretend guest's serial port and wait until the tablet has noticed."""
    guest.close()
    wait_until(lambda: tablet.port is None)


def give_up(tablet: relay.Tablet, thread: threading.Thread) -> None:
    """Make a tablet that connects stop trying, and wait until its thread has ended."""
    tablet.closing.set()
    thread.join(5)


def pen(place: Tuple[int, int], buttons: Tuple[bool, bool]) -> Tuple[int, int, bool, bool]:
    """A pen report as the tests compare it: where on the tablet, tip, side switch."""
    return ON_TABLET[place] + buttons


def twice(*states: Tuple[Tuple[int, int], Tuple[bool, bool]]) -> List[tuple]:
    """The reports for a row of states, each of which the relay says twice."""
    return [pen(place, buttons) for place, buttons in states for _ in range(2)]


class Session:
    """A pretend viewer and a pretend display on socket pairs, with the relay between them."""

    def __init__(self, test: unittest.TestCase, pen_tablet: Optional[relay.Tablet]) -> None:
        """Start the relay's side and go through the greeting."""
        self.viewer, viewer_side = socket.socketpair()
        display_side, self.display = socket.socketpair()
        self.sockets = [self.viewer, viewer_side, display_side, self.display]
        self.session = relay.Viewer(viewer_side, display_side, pen_tablet)
        self.received = b""
        threading.Thread(target=self.run, daemon=True).start()
        self.display.sendall(base.DISPLAY_HELLO)
        self.viewer.sendall(base.HELLO)
        test.addCleanup(self.close)

    def run(self) -> None:
        """Run the relay's reader until the pretend viewer is closed."""
        try:
            self.session.run()
        except (EOFError, OSError):
            pass
        finally:
            self.session.finish()

    def point(self, buttons: int, place: Tuple[int, int]) -> None:
        """Send one pointer message as the viewer."""
        self.viewer.sendall(base.pointer(buttons, *place))

    def at_display(self, quiet: float = 0.15) -> List[tuple]:
        """Every message the display has received so far, once nothing more is coming."""
        self.received += base.drain(self.display, quiet)
        return base.parse(self.received)

    def mouse_messages(self) -> List[tuple]:
        """The pointer messages among them: what the guest's mouse was sent."""
        return [message for message in self.at_display() if message[0] == "p"]

    def close(self) -> None:
        """Close both ends of both socket pairs."""
        for sock in self.sockets:
            sock.close()


class WithTablet(unittest.TestCase):
    """A pretend tablet on a socket of its own for each test, and helpers to use it."""

    # False: the tablet listens and the guest's side connects (SMOOTH_TABLET). True: the guest's
    # side listens and the tablet connects, trying again every 20 ms (SMOOTH_TABLET_CONNECT).
    QEMU_LISTENS = False

    def setUp(self):
        folder = tempfile.mkdtemp(prefix="tablet-")
        self.addCleanup(shutil.rmtree, folder, True)
        self.path = os.path.join(folder, "tablet.sock")
        noting = mock.patch.object(relay, "note")
        self.notes = noting.start()
        self.addCleanup(noting.stop)
        self.tablet = relay.Tablet(relay.tablet_area(relay.TABLET_AREA), 0.002)
        if self.QEMU_LISTENS:
            quick = mock.patch.object(relay, "TABLET_RETRY", 0.02)
            quick.start()
            self.addCleanup(quick.stop)
            self.addCleanup(give_up, self.tablet, self.tablet.connect(self.path))
        else:
            self.tablet.listen(self.path)

    def guest(self, started: bool = True) -> FakeTabletGuest:
        """A pretend guest on the tablet's socket, by default with its driver started."""
        listener = listening(self.path) if self.QEMU_LISTENS else None
        guest = FakeTabletGuest(self.path, listener=listener)
        self.addCleanup(hang_up, guest, self.tablet)
        self.assertTrue(wait_until(lambda: self.tablet.port is not None))
        if started:
            guest.start_driver()
            self.assertTrue(wait_until(self.tablet.in_use))
        return guest

    def assert_reports(self, guest: FakeTabletGuest, expected: List[tuple]) -> None:
        """Fail unless the guest's driver has read exactly these reports, in this order."""
        reports = guest.wait_for_reports(len(expected))
        # A report too many would be there a moment later.
        time.sleep(0.05)
        reports = guest.wait_for_reports(len(expected))
        self.assertEqual([report[:4] for report in reports], expected)

    def noted(self) -> str:
        """Everything the relay has said on standard error so far."""
        return "\n".join(str(call.args[0]) for call in self.notes.call_args_list)


class PenReports(unittest.TestCase):
    """The seven bytes of a report, and where on the tablet a place on the screen is."""

    def test_the_seven_bytes_of_a_report(self):
        # Written out by hand from the layout: the kind of report the real driver acted on.
        self.assertEqual(relay.pen_report(2524, 1893, False, False).hex(), "e0135c000e6540")
        self.assertEqual(relay.pen_report(2524, 1893, True, False).hex(), "ec135c0c0e653f")
        self.assertEqual(relay.pen_report(172, 170, False, True).hex(), "e8012c10012a40")

    def test_a_report_read_back_says_what_was_put_in(self):
        self.assertEqual(read_report(relay.pen_report(2525, 1891, False, False)),
                         (2525, 1891, False, False, 0))
        self.assertEqual(read_report(relay.pen_report(2525, 1891, True, False)),
                         (2525, 1891, True, False, 255))
        self.assertEqual(read_report(relay.pen_report(171, 166, False, True)),
                         (171, 166, False, True, 0))
        self.assertEqual(read_report(relay.pen_report(4870, 3610, True, True)),
                         (4870, 3610, True, True, 255))
        self.assertIsNone(read_report(bytes([0x80, 0, 0, 0, 0, 0, 0x40])))

    def test_only_the_first_byte_of_a_report_has_its_top_bit_set(self):
        for x, y in ((0, 0), (5040, 3780), (0xFFFF, 0xFFFF), (-5, 70000)):
            for tip, side in (HOVER, TIP, SIDE):
                with self.subTest(x=x, y=y, tip=tip, side=side):
                    report = relay.pen_report(x, y, tip, side)
                    self.assertEqual(len(report), 7)
                    self.assertEqual([byte >> 7 for byte in report], [1, 0, 0, 0, 0, 0, 0])

    def test_places_measured_on_the_real_guest(self):
        tablet = relay.Tablet(relay.tablet_area(relay.TABLET_AREA), 0.0)
        for place, on_tablet in ON_TABLET.items():
            with self.subTest(place=place):
                self.assertEqual(tablet.place(SCREEN, *place), on_tablet)

    def test_a_place_off_the_screen_counts_as_its_edge(self):
        tablet = relay.Tablet(relay.tablet_area(relay.TABLET_AREA), 0.0)
        self.assertEqual(tablet.place(SCREEN, 5000, 5000), ON_TABLET[FAR_CORNER])

    def test_another_screen_size_covers_the_same_part_of_the_tablet(self):
        tablet = relay.Tablet(relay.tablet_area(relay.TABLET_AREA), 0.0)
        left, top, right, bottom = AREA
        for width, height in ((800, 600), (1024, 768), (1600, 1200)):
            with self.subTest(width=width):
                first = tablet.place((width, height), 0, 0)
                last = tablet.place((width, height), width - 1, height - 1)
                # Half a pixel in from each edge of the area, as on the 640x480 screen.
                self.assertAlmostEqual(first[0], left + (right - left) / width / 2, delta=1)
                self.assertAlmostEqual(first[1], top + (bottom - top) / height / 2, delta=1)
                self.assertAlmostEqual(last[0], right - (right - left) / width / 2, delta=1)
                self.assertAlmostEqual(last[1], bottom - (bottom - top) / height / 2, delta=1)

    def test_settings_that_make_no_sense_are_refused(self):
        self.assertEqual(relay.tablet_area("1,2,30,40.5"), (1.0, 2.0, 30.0, 40.5))
        for text in ("", "1,2,3", "1,2,3,4,5", "a,b,c,d", "30,2,10,40", "1,40,30,2"):
            with self.subTest(text=text):
                with self.assertRaises(SystemExit):
                    relay.tablet_area(text)

    def test_both_ways_of_meeting_qemu_at_once_are_refused(self):
        both = mock.patch.multiple(
            relay, TABLET="/nowhere/a.sock", TABLET_CONNECT="/nowhere/b.sock")
        with both, mock.patch.object(socket, "socket") as opened:
            with self.assertRaises(SystemExit) as refused:
                relay.main()
        self.assertIn("not both", str(refused.exception))
        # Refused before anything was opened or listened on.
        opened.assert_not_called()


class DriverQuestions(WithTablet):
    """What the pretend tablet answers to the guest's driver."""

    def test_model_line_settings_and_ts_are_answered(self):
        guest = self.guest(started=False)
        guest.send(b"~#")
        self.assertTrue(guest.answered(b"~#CT-0045R,V1.3-5,"))
        guest.send(b"\rRE\r")
        self.assertTrue(guest.answered(b"96,N,8,0"))
        guest.send(b"TS\xc1\n")
        self.assertTrue(guest.answered(b"\xa3\x7f\x16\x03\x7f\x7f\x00"))

    def test_commands_that_arrive_in_pieces(self):
        guest = self.guest(started=False)
        for piece in (b"~", b"#", b"\rS", b"T", b"\r"):
            guest.send(piece)
            time.sleep(0.02)
        self.assertTrue(guest.answered(b"~#CT-0045R,V1.3-5,"))
        self.assertTrue(wait_until(self.tablet.in_use))

    def test_commands_it_does_not_know_and_rubbish_get_no_answer(self):
        guest = self.guest(started=False)
        guest.send(b"SU3\rIT3\r@@\n" + b"x" * 200 + b"\r")
        guest.send(b"\rRE\r")
        self.assertTrue(guest.answered(b"96,N,8,0"))
        self.assertEqual(guest.answers, b"96,N,8,0")
        self.assertFalse(self.tablet.in_use())

    def test_the_whole_conversation_of_the_real_driver(self):
        guest = self.guest()
        self.assertEqual(guest.answers.count(b"~#CT-0045R,V1.3-5,"), 5)
        self.assertEqual(guest.reports, [])
        self.assertIn("asked for pen reports", self.noted())


class PointerToTablet(WithTablet):
    """Where a viewer's pointer messages go, and what the guest's driver is told."""

    def test_before_the_driver_asks_the_mouse_is_used(self):
        guest = self.guest(started=False)
        session = Session(self, self.tablet)
        session.point(0, ELSEWHERE)
        self.assertEqual(session.mouse_messages()[-1], ("p", 0) + ELSEWHERE)
        self.assertEqual(guest.reports, [])

    def test_without_a_guest_on_the_socket_the_mouse_is_used(self):
        session = Session(self, self.tablet)
        session.point(0, ELSEWHERE)
        self.assertEqual(session.mouse_messages()[-1], ("p", 0) + ELSEWHERE)

    def test_once_the_driver_asked_the_pen_is_used_and_the_mouse_left_alone(self):
        guest = self.guest()
        session = Session(self, self.tablet)
        for place in (MIDDLE, FAR_CORNER, CORNER):
            session.point(0, place)
            time.sleep(0.05)
        # Each move is said once, and once more because nothing followed it at once.
        self.assert_reports(guest, twice((MIDDLE, HOVER), (FAR_CORNER, HOVER), (CORNER, HOVER)))
        self.assertEqual(session.mouse_messages(), [])

    def test_moves_that_follow_each_other_at_once_are_said_once_each(self):
        guest = self.guest()
        session = Session(self, self.tablet)
        # A press holds the sender for a moment, so that the moves behind it queue up one by one:
        # a key between two moves keeps them from being merged.
        session.viewer.sendall(
            base.pointer(1, *MIDDLE) + base.pointer(1, *FAR_CORNER) + base.key(1, base.SHIFT)
            + base.pointer(1, *CORNER) + base.key(0, base.SHIFT) + base.pointer(1, *ELSEWHERE)
        )
        self.assert_reports(
            guest,
            twice((MIDDLE, HOVER), (MIDDLE, TIP))
            + [pen(FAR_CORNER, TIP), pen(CORNER, TIP)] + twice((ELSEWHERE, TIP)),
        )

    def test_a_tap_far_away_is_shown_there_before_it_is_pressed(self):
        guest = self.guest()
        session = Session(self, self.tablet)
        session.point(0, MIDDLE)
        time.sleep(0.05)
        # A touch viewer's tap: the button goes down at a new place, and up again.
        session.viewer.sendall(base.pointer(1, *ELSEWHERE) + base.pointer(0, *ELSEWHERE))
        self.assert_reports(
            guest,
            twice((MIDDLE, HOVER), (ELSEWHERE, HOVER), (ELSEWHERE, TIP), (ELSEWHERE, HOVER)),
        )

    def test_the_first_message_of_all_may_be_a_press(self):
        guest = self.guest()
        session = Session(self, self.tablet)
        session.point(1, ELSEWHERE)
        self.assert_reports(guest, twice((ELSEWHERE, HOVER), (ELSEWHERE, TIP)))

    def test_a_drag_is_let_go_where_it_ends(self):
        guest = self.guest()
        session = Session(self, self.tablet)
        session.point(0, MIDDLE)
        session.point(1, MIDDLE)
        time.sleep(0.05)
        # The button comes up in the same message as the last move.
        session.point(0, ELSEWHERE)
        self.assert_reports(
            guest,
            twice((MIDDLE, HOVER), (MIDDLE, TIP), (ELSEWHERE, TIP), (ELSEWHERE, HOVER)),
        )

    def test_the_right_button_is_the_side_switch(self):
        guest = self.guest()
        session = Session(self, self.tablet)
        session.viewer.sendall(base.pointer(4, *ELSEWHERE) + base.pointer(0, *ELSEWHERE))
        self.assert_reports(
            guest, twice((ELSEWHERE, HOVER), (ELSEWHERE, SIDE), (ELSEWHERE, HOVER))
        )

    def test_middle_button_and_wheel_are_not_passed_on(self):
        guest = self.guest()
        session = Session(self, self.tablet)
        session.point(0, ELSEWHERE)
        for buttons in (2, 0, 8, 0, 16, 0):
            session.point(buttons, ELSEWHERE)
        self.assert_reports(guest, twice((ELSEWHERE, HOVER)))
        self.assertEqual(session.mouse_messages(), [])

    def test_keys_still_go_to_the_display_in_their_order(self):
        guest = self.guest()
        session = Session(self, self.tablet)
        session.viewer.sendall(
            base.pointer(0, *ELSEWHERE) + base.key(1, base.SHIFT) + base.pointer(1, *ELSEWHERE)
            + base.pointer(0, *ELSEWHERE) + base.key(0, base.SHIFT)
        )
        self.assert_reports(
            guest, twice((ELSEWHERE, HOVER), (ELSEWHERE, TIP), (ELSEWHERE, HOVER))
        )
        self.assertEqual(session.at_display(), [("k", 1, base.SHIFT), ("k", 0, base.SHIFT)])

    def test_when_the_driver_stops_the_reports_the_mouse_is_used_again(self):
        guest = self.guest()
        session = Session(self, self.tablet)
        session.point(0, MIDDLE)
        self.assert_reports(guest, twice((MIDDLE, HOVER)))
        guest.send(b"\rSP\r")
        self.assertTrue(wait_until(lambda: not self.tablet.in_use()))
        session.point(0, ELSEWHERE)
        mouse = session.mouse_messages()
        # The mouse starts with its push into the corner: where its pointer is was not known.
        self.assertIn(("p", 0, 0, 0), mouse)
        self.assertEqual(mouse[-1], ("p", 0) + ELSEWHERE)
        self.assert_reports(guest, twice((MIDDLE, HOVER)))

    def test_a_guest_that_stops_reading_gets_the_mouse_until_it_reads_again(self):
        guest = self.guest()
        session = Session(self, self.tablet)
        guest.reading.clear()
        time.sleep(0.15)
        # The first report is sent and stays unread. The next waits for it, and gives up.
        session.point(0, MIDDLE)
        session.point(1, ELSEWHERE)
        self.assertTrue(wait_until(lambda: self.tablet.deaf, 2.0))
        self.assertEqual(session.mouse_messages()[-1], ("p", 1) + ELSEWHERE)
        self.assertIn("not reading its serial port", self.noted())
        # From then on the mouse gets every message without that wait.
        before = time.monotonic()
        session.point(0, ELSEWHERE)
        self.assertEqual(session.mouse_messages()[-1], ("p", 0) + ELSEWHERE)
        self.assertLess(time.monotonic() - before, relay.TABLET_PATIENCE)
        sent_to_the_mouse = len(session.mouse_messages())
        # The guest reads again: what was waiting, and then the pen as before.
        guest.reading.set()
        self.assert_reports(guest, [pen(MIDDLE, HOVER)])
        session.point(0, FAR_CORNER)
        self.assert_reports(guest, [pen(MIDDLE, HOVER)] + twice((FAR_CORNER, HOVER)))
        self.assertEqual(len(session.mouse_messages()), sent_to_the_mouse)
        self.assertIn("reads its serial port again", self.noted())

    def test_a_press_from_before_the_mouse_took_over_is_let_go_where_it_was(self):
        guest = self.guest()
        session = Session(self, self.tablet)
        session.point(1, MIDDLE)
        pressed = twice((MIDDLE, HOVER), (MIDDLE, TIP))
        self.assert_reports(guest, pressed)
        guest.reading.clear()
        time.sleep(0.15)
        # One report of the drag is sent and stays unread; saying it again gives up.
        session.point(1, ELSEWHERE)
        self.assertTrue(wait_until(lambda: self.tablet.deaf, 2.0))
        # The viewer lets go. The mouse is told; the pen cannot be.
        session.point(0, ELSEWHERE)
        self.assertEqual(session.mouse_messages()[-1], ("p", 0) + ELSEWHERE)
        guest.reading.set()
        self.assert_reports(guest, pressed + [pen(ELSEWHERE, TIP)])
        # The pen is let go where it was, and only then shown at the next place: no drag there.
        session.point(0, FAR_CORNER)
        self.assert_reports(
            guest,
            pressed + [pen(ELSEWHERE, TIP)] + twice((ELSEWHERE, HOVER), (FAR_CORNER, HOVER)),
        )

    def test_a_viewer_that_leaves_while_the_guest_is_not_reading_is_let_go_of_later(self):
        guest = self.guest()
        first, second = Session(self, self.tablet), Session(self, self.tablet)
        first.point(1, MIDDLE)
        pressed = twice((MIDDLE, HOVER), (MIDDLE, TIP))
        self.assert_reports(guest, pressed)
        guest.reading.clear()
        time.sleep(0.15)
        first.point(1, ELSEWHERE)
        self.assertTrue(wait_until(lambda: self.tablet.deaf, 2.0))
        # The first viewer goes with the button held, and the guest cannot be told now.
        first.viewer.close()
        self.assertTrue(wait_until(lambda: self.tablet.lapsed))
        guest.reading.set()
        self.assert_reports(guest, pressed + [pen(ELSEWHERE, TIP)])
        # Another viewer's move does not drag with that button.
        second.point(0, FAR_CORNER)
        self.assert_reports(
            guest,
            pressed + [pen(ELSEWHERE, TIP)] + twice((ELSEWHERE, HOVER), (FAR_CORNER, HOVER)),
        )

    def test_a_press_that_only_half_reached_the_pen_is_let_go_and_the_mouse_starts_afresh(self):
        guest = self.guest(started=False)
        session = Session(self, self.tablet)
        session.point(0, MIDDLE)
        far_out = ("p", 0, relay.HOME_FROM[0], relay.HOME_FROM[1])
        self.assertEqual(session.mouse_messages().count(far_out), 1)
        guest.start_driver()
        self.assertTrue(wait_until(self.tablet.in_use))
        real_send = self.tablet.send
        sent: List[tuple] = []

        def three_and_no_more(report: Tuple[int, int, bool, bool]) -> bool:
            """Send the first three reports; after that the guest counts as not reading."""
            sent.append(report)
            if len(sent) <= 3:
                return real_send(report)
            self.tablet.deaf = True
            return False

        # The press goes out once, its repeat does not: the viewer is given the mouse.
        with mock.patch.object(self.tablet, "send", side_effect=three_and_no_more):
            session.point(1, ELSEWHERE)
            self.assertTrue(wait_until(lambda: len(sent) == 4))
            self.assertEqual(session.mouse_messages()[-1], ("p", 1) + ELSEWHERE)
        # The pen has moved the pointer, so the mouse was pushed into the corner once more.
        self.assertEqual(session.mouse_messages().count(far_out), 2)
        half = twice((ELSEWHERE, HOVER)) + [pen(ELSEWHERE, TIP)]
        self.assert_reports(guest, half)
        # Back on the pen: the half-made press is let go where it was, before the move.
        session.point(0, FAR_CORNER)
        self.assert_reports(guest, half + twice((ELSEWHERE, HOVER), (FAR_CORNER, HOVER)))
        self.assertEqual(session.mouse_messages()[-1], ("p", 0) + ELSEWHERE)

    def test_a_report_that_could_not_be_sent_is_not_remembered_as_said(self):
        guest = self.guest()
        here = pen(MIDDLE, HOVER)
        with self.tablet.turn:
            self.assertTrue(self.tablet.send(here))
            with mock.patch.object(self.tablet, "say", return_value=False):
                self.assertFalse(self.tablet.send(pen(ELSEWHERE, TIP)))
        self.assertEqual((self.tablet.pen, self.tablet.times), (here, 1))
        self.assert_reports(guest, [here])

    def test_a_viewer_that_leaves_with_the_button_held_lets_go(self):
        guest = self.guest()
        session = Session(self, self.tablet)
        session.point(1, ELSEWHERE)
        self.assert_reports(guest, twice((ELSEWHERE, HOVER), (ELSEWHERE, TIP)))
        session.viewer.close()
        self.assert_reports(
            guest, twice((ELSEWHERE, HOVER), (ELSEWHERE, TIP), (ELSEWHERE, HOVER))
        )

    def test_a_viewer_that_leaves_does_not_let_go_of_another_viewers_button(self):
        guest = self.guest()
        first, second = Session(self, self.tablet), Session(self, self.tablet)
        first.point(1, MIDDLE)
        self.assert_reports(guest, twice((MIDDLE, HOVER), (MIDDLE, TIP)))
        second.point(1, ELSEWHERE)
        both = twice((MIDDLE, HOVER), (MIDDLE, TIP), (ELSEWHERE, TIP))
        self.assert_reports(guest, both)
        first.viewer.close()
        self.assertTrue(wait_until(lambda: first.session.done))
        self.assert_reports(guest, both)
        second.viewer.close()
        self.assert_reports(guest, both + twice((ELSEWHERE, HOVER)))

    def test_a_button_held_on_the_mouse_is_let_go_when_the_pen_takes_over(self):
        guest = self.guest(started=False)
        session = Session(self, self.tablet)
        session.point(1, MIDDLE)
        self.assertEqual(session.mouse_messages()[-1], ("p", 1) + MIDDLE)
        guest.start_driver()
        self.assertTrue(wait_until(self.tablet.in_use))
        session.point(1, ELSEWHERE)
        self.assert_reports(guest, twice((ELSEWHERE, HOVER), (ELSEWHERE, TIP)))
        self.assertEqual(session.mouse_messages()[-1], ("p", 0) + MIDDLE)

    def test_two_viewers_share_the_one_pen(self):
        guest = self.guest()
        first, second = Session(self, self.tablet), Session(self, self.tablet)
        first.point(0, MIDDLE)
        self.assert_reports(guest, twice((MIDDLE, HOVER)))
        second.point(1, ELSEWHERE)
        self.assert_reports(
            guest, twice((MIDDLE, HOVER), (ELSEWHERE, HOVER), (ELSEWHERE, TIP))
        )

    def test_the_socket_is_closed_with_the_lock_held_when_qemu_leaves(self):
        port = mock.Mock()
        port.close.side_effect = lambda: self.assertTrue(self.tablet.lock.locked())
        self.tablet.gone(port)
        port.close.assert_called_once_with()

    def test_a_closed_socket_has_nothing_unread(self):
        one, other = socket.socketpair()
        other.close()
        one.close()
        self.assertEqual(relay.unread(one), 0)

    def test_when_qemu_connects_again_the_driver_has_to_ask_again(self):
        guest = self.guest()
        session = Session(self, self.tablet)
        session.point(0, MIDDLE)
        self.assert_reports(guest, twice((MIDDLE, HOVER)))
        hang_up(guest, self.tablet)
        self.assertIsNone(self.tablet.port)
        again = self.guest(started=False)
        session.point(0, ELSEWHERE)
        self.assertEqual(session.mouse_messages()[-1], ("p", 0) + ELSEWHERE)
        again.start_driver()
        self.assertTrue(wait_until(self.tablet.in_use))
        session.point(0, FAR_CORNER)
        self.assert_reports(again, twice((FAR_CORNER, HOVER)))


class SocketFile(unittest.TestCase):
    """The Unix socket QEMU connects to."""

    def setUp(self):
        folder = tempfile.mkdtemp(prefix="tablet-")
        self.addCleanup(shutil.rmtree, folder, True)
        self.path = os.path.join(folder, "tablet.sock")
        noting = mock.patch.object(relay, "note")
        self.notes = noting.start()
        self.addCleanup(noting.stop)

    def test_listening_warns_about_a_qemu_that_connects_again_and_again(self):
        relay.Tablet(AREA, 0.0).listen(self.path)
        said = " ".join(str(call.args[0]) for call in self.notes.call_args_list)
        self.assertIn("reconnect-ms", said)
        self.assertIn("do not stop this relay while the guest runs", said)
        self.assertIn(self.path, said)

    def test_it_is_for_this_user_only(self):
        relay.Tablet(AREA, 0.0).listen(self.path)
        mode = os.stat(self.path).st_mode
        self.assertTrue(stat.S_ISSOCK(mode))
        self.assertEqual(stat.S_IMODE(mode), 0o600)

    def test_a_socket_file_left_behind_is_replaced(self):
        left_behind = socket.socket(socket.AF_UNIX)
        left_behind.bind(self.path)
        left_behind.close()
        tablet = relay.Tablet(AREA, 0.0)
        tablet.listen(self.path)
        guest = FakeTabletGuest(self.path)
        self.addCleanup(hang_up, guest, tablet)
        self.assertTrue(wait_until(lambda: tablet.port is not None))

    def test_a_socket_something_listens_on_is_left_alone(self):
        relay.Tablet(AREA, 0.0).listen(self.path)
        with self.assertRaises(SystemExit):
            relay.Tablet(AREA, 0.0).listen(self.path)
        self.assertTrue(stat.S_ISSOCK(os.stat(self.path).st_mode))
        # The check was a connection that came and went: the first tablet says both.
        self.assertTrue(wait_until(lambda: self.notes.call_count >= 2))

    def test_a_socket_that_cannot_be_asked_is_left_alone(self):
        left_behind = socket.socket(socket.AF_UNIX)
        left_behind.bind(self.path)
        left_behind.close()
        # As for a socket of another user's program: it may well be listening.
        refused = PermissionError(13, "Permission denied")
        with mock.patch.object(socket.socket, "connect", side_effect=refused):
            with self.assertRaises(SystemExit):
                relay.Tablet(AREA, 0.0).listen(self.path)
        self.assertTrue(stat.S_ISSOCK(os.stat(self.path).st_mode))

    def test_a_folder_that_is_not_there_is_reported(self):
        with self.assertRaises(SystemExit):
            relay.Tablet(AREA, 0.0).listen(os.path.join(self.path, "no", "such", "folder"))


class QemuListens(WithTablet):
    """The other way round: the guest's side listens on the socket and the tablet connects."""

    QEMU_LISTENS = True
    NOT_YET = "no connection to QEMU's socket"

    def tries(self) -> int:
        """How many times the tablet has said that it could not connect yet."""
        return self.noted().count(self.NOT_YET)

    def test_once_the_driver_asked_the_pen_is_used_and_the_mouse_left_alone(self):
        guest = self.guest()
        session = Session(self, self.tablet)
        session.point(0, MIDDLE)
        session.point(1, MIDDLE)
        session.point(0, MIDDLE)
        self.assert_reports(guest, twice((MIDDLE, HOVER), (MIDDLE, TIP), (MIDDLE, HOVER)))
        self.assertEqual(session.mouse_messages(), [])

    def test_it_keeps_trying_until_the_socket_is_there_and_says_why_once(self):
        # Seven or so tries by now, at 20 ms each.
        time.sleep(0.15)
        self.assertIsNone(self.tablet.port)
        self.assertEqual(self.tries(), 1)
        self.assertIn("No such file", self.noted())
        self.guest()
        self.assertEqual(self.tries(), 1)

    def test_before_there_is_a_connection_the_mouse_is_used(self):
        session = Session(self, self.tablet)
        session.point(0, MIDDLE)
        self.assertEqual(session.mouse_messages()[-1], ("p", 0) + MIDDLE)

    def test_when_the_connection_ends_it_connects_again_and_the_driver_has_to_ask_again(self):
        guest = self.guest()
        session = Session(self, self.tablet)
        session.point(0, MIDDLE)
        self.assert_reports(guest, twice((MIDDLE, HOVER)))
        hang_up(guest, self.tablet)
        again = self.guest(started=False)
        session.point(0, ELSEWHERE)
        self.assertEqual(session.mouse_messages()[-1], ("p", 0) + ELSEWHERE)
        again.start_driver()
        self.assertTrue(wait_until(self.tablet.in_use))
        session.point(0, FAR_CORNER)
        self.assert_reports(again, twice((FAR_CORNER, HOVER)))

    def test_a_socket_file_nothing_listens_on_is_left_where_it_is(self):
        # What a QEMU that has stopped can leave behind. The file is QEMU's to remove.
        left_behind = socket.socket(socket.AF_UNIX)
        left_behind.bind(self.path)
        left_behind.close()
        self.assertTrue(wait_until(lambda: "Connection refused" in self.noted()))
        time.sleep(0.1)
        self.assertTrue(stat.S_ISSOCK(os.stat(self.path).st_mode))
        self.assertEqual(self.noted().count("Connection refused"), 1)
        self.guest()

    @unittest.skipIf(os.geteuid() == 0, "root may open any socket file")
    def test_a_socket_it_may_not_open_yet_is_tried_until_it_may(self):
        # As when QEMU runs as another user and its socket is handed over a moment later. The
        # file is closed to everyone before anything listens on it: a connection made in between
        # would stay, whatever the file's mode says afterwards.
        listener = socket.socket(socket.AF_UNIX)
        self.addCleanup(listener.close)
        listener.bind(self.path)
        os.chmod(self.path, 0)
        listener.listen(1)
        self.assertTrue(wait_until(lambda: "Permission denied" in self.noted()))
        time.sleep(0.1)
        self.assertIsNone(self.tablet.port)
        self.assertEqual(self.noted().count("Permission denied"), 1)
        os.chmod(self.path, 0o600)
        self.assertTrue(wait_until(lambda: self.tablet.port is not None))

    def test_another_end_that_hangs_up_at_once_is_not_tried_without_a_pause(self):
        listener = listening(self.path)
        self.addCleanup(listener.close)
        listener.settimeout(0.05)
        taken = 0
        until = time.monotonic() + 0.4
        while time.monotonic() < until:
            try:
                listener.accept()[0].close()
            except socket.timeout:
                continue
            taken += 1
        # One try every 20 ms: about twenty in this time. Without a pause it is thousands.
        self.assertGreater(taken, 3)
        self.assertLess(taken, 40)

    def test_after_it_is_told_to_give_up_it_does_not_connect_again(self):
        self.tablet.closing.set()
        time.sleep(0.1)
        listener = listening(self.path)
        self.addCleanup(listener.close)
        time.sleep(0.1)
        self.assertIsNone(self.tablet.port)


class WholeWayThrough(unittest.TestCase):
    """The measurement tool, the relay in tablet mode and a pretend guest, read from the picture.

    The pretend guest's mouse moves at most 127 pixels per message and the tool sends each move
    as one jump, so a move can only land on target through the pen.
    """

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

    def guest(
        self, width: int = 640, height: int = 480, assumed: str = relay.TABLET_AREA,
        drop_every: int = 0, qemu_listens: bool = False,
    ) -> Tuple[fake_vnc.FakeDisplay, FakeTabletGuest]:
        """A pretend guest with a screen, a 127-pixel mouse and a started tablet driver.

        assumed is the relay's SMOOTH_TABLET_AREA; the pretend driver always uses the real one.
        With drop_every=N the pretend driver drops every Nth report. With qemu_listens the
        guest's side listens on the socket and the tablet connects to it.
        """
        folder = tempfile.mkdtemp(prefix="tablet-")
        self.addCleanup(shutil.rmtree, folder, True)
        path = os.path.join(folder, "tablet.sock")
        noting = mock.patch.object(relay, "note")
        noting.start()
        self.addCleanup(noting.stop)
        display = fake_vnc.FakeDisplay(width, height, limit=127)
        self.addCleanup(display.close)
        tablet = relay.Tablet(relay.tablet_area(assumed), 0.0)
        listener = None
        if qemu_listens:
            listener = listening(path)
            self.addCleanup(give_up, tablet, tablet.connect(path))
        else:
            tablet.listen(path)
        using = mock.patch.multiple(relay, TARGET=display.port, tablet=tablet)
        using.start()
        self.addCleanup(using.stop)
        guest = FakeTabletGuest(path, display, drop_every=drop_every, listener=listener)
        self.addCleanup(hang_up, guest, tablet)
        guest.start_driver()
        self.assertTrue(wait_until(tablet.in_use))
        return display, guest

    def measure(self, *options: str) -> str:
        """Run the tool through the relay, with a fifth of its usual waits and five moves."""
        return measuring.measure(self.port, "--count", "5", *options, waits=0.2)

    def test_jumps_land_on_target_and_the_mouse_is_never_moved(self):
        display, guest = self.guest()
        printed = self.measure()
        self.assertIn("On target (error 0): 5.", measuring.summary(printed))
        self.assertNotIn("Longer moves: 0 on target of 0.", measuring.summary(printed))
        self.assertEqual(display.mouse_messages, 0)
        self.assertGreater(len(guest.reports), 5)

    def test_jumps_land_on_target_when_the_guests_side_listens(self):
        display, guest = self.guest(qemu_listens=True)
        printed = self.measure()
        self.assertIn("On target (error 0): 5.", measuring.summary(printed))
        self.assertEqual(display.mouse_messages, 0)
        self.assertGreater(len(guest.reports), 5)

    def test_on_a_larger_screen_too(self):
        display, _guest = self.guest(1024, 768)
        printed = self.measure()
        self.assertIn("On target (error 0): 5.", measuring.summary(printed))
        self.assertEqual(display.mouse_messages, 0)

    def test_taps_leave_dots_at_the_target(self):
        display, _guest = self.guest()
        printed = self.measure("--mode", "tap", "--area", measuring.AREA)
        self.assertIn("# taps: 5 of 5 left a dot", measuring.summary(printed))
        self.assertEqual(display.mouse_messages, 0)

    def test_drags_begin_and_end_where_asked(self):
        display, _guest = self.guest()
        printed = self.measure("--mode", "drag", "--area", measuring.AREA)
        self.assertIn("# drags: 5 of 5 began and ended", measuring.summary(printed))
        self.assertEqual(display.mouse_messages, 0)

    def test_quick_taps_all_leave_their_dot(self):
        display, _guest = self.guest()
        printed = self.measure(
            "--mode", "quick", "--area", measuring.AREA, "--count", "30", "--hold", "0.01",
            "--every", "0",
        )
        self.assertIn("30 of 30 left a dot on the pixel asked for. No dot there: 0. "
                      "New black pixels anywhere else in the area: 0.", measuring.summary(printed))
        self.assertEqual(display.mouse_messages, 0)

    def test_a_driver_that_drops_every_second_report_loses_no_tap(self):
        display, guest = self.guest(drop_every=2)
        printed = self.measure("--mode", "tap", "--area", measuring.AREA)
        self.assertIn("# taps: 5 of 5 left a dot", measuring.summary(printed))
        self.assertEqual(display.mouse_messages, 0)
        self.assertGreater(guest.dropped, 20)

    def test_a_driver_that_drops_every_third_report_loses_no_drag(self):
        display, guest = self.guest(drop_every=3)
        printed = self.measure("--mode", "drag", "--area", measuring.AREA)
        self.assertIn("# drags: 5 of 5 began and ended", measuring.summary(printed))
        self.assertEqual(display.mouse_messages, 0)
        self.assertGreater(guest.dropped, 20)

    def test_a_wrong_area_shows_in_the_measurement_which_then_gives_the_right_one(self):
        # The relay is told that the driver spreads the whole tablet over the screen.
        assumed = "0,0,5040,3780"
        self.guest(assumed=assumed)
        printed = measuring.measure(
            self.port, "--count", "8", "--tablet-area", assumed, waits=0.2
        )
        summary = measuring.summary(printed)
        self.assertIn("On target (error 0): 0.", summary)
        found = summary.rsplit("SMOOTH_TABLET_AREA=", 1)[1].split(",")
        for number, real in zip(found, AREA):
            with self.subTest(real=real):
                # 640 pixels across 4706 units: a pixel is about 7 units wide.
                self.assertAlmostEqual(float(number), real, delta=8)

    def test_with_the_right_area_the_measurement_gives_the_same_area_back(self):
        self.guest()
        printed = measuring.measure(
            self.port, "--count", "8", "--tablet-area", relay.TABLET_AREA, waits=0.2
        )
        summary = measuring.summary(printed)
        self.assertIn("landed x = 1.0000 * target x +0.00", summary)
        self.assertIn("SMOOTH_TABLET_AREA=" + relay.TABLET_AREA, summary)


if __name__ == "__main__":
    unittest.main()
