"""A pretend guest with a driver for a Wacom serial tablet, for tests that need no QEMU.

It connects to the Unix socket of the relay's pretend tablet, as QEMU does for the guest's serial
port, or takes the tablet's connection from a socket it is given (listening(), below), as a QEMU
that listens does. Then it behaves the way Wacom's Windows 95 driver was seen to behave on a real
guest:

- It asks for the model five times, stops the pen reports, sends the command TS, asks for pen
  reports and then sets two things a real tablet has (SU, IT), in that order.
- It spreads a fixed part of the tablet (AREA) evenly over the whole screen.
- A press or release that comes in the same report as a jump is taken at the place the pen had
  before the jump.
- Now and then it drops a report. The real driver does that to a report that follows another
  before Windows has dealt with the first, and never to two in a row at the spacing the relay
  uses. The pretend one, asked to (drop_every=N), drops every Nth report, so that a test comes
  out the same each time.

Reports are read back with the table below, which says where each part of a report sits in its
seven bytes. That checks the relay against this description of the layout and no more: that the
layout is right was checked on the real guest, where Wacom's own driver put the pointer on the
pixel asked for. With a display (fake_vnc.FakeDisplay), each report moves that display's arrow
and draws while the tip is pressed, so a test can read the result back from the picture.
"""
from __future__ import annotations

import os
import socket
import threading
import time
from typing import List, Optional, Tuple

import fake_vnc

# The part of the tablet the pretend driver spreads over the screen: left, top, right, bottom in
# the tablet's units. Measured on the real driver at 640x480.
AREA = (167.9, 166.1, 4872.9, 3613.0)
# The model text of a PenPartner, as in QEMU's chardev/wctablet.c (MIT licence: its notice is in
# vnc_pointer_relay.py and in CREDITS.md).
MODEL = b"~#CT-0045R,V1.3-5,"
# What a report says: x, y (tablet units), tip pressed, side switch pressed, pressure (0 to 255).
Report = Tuple[int, int, bool, bool, int]
# One run of bits inside a report: which of the seven bytes, its lowest bit there, how many bits.
Bits = Tuple[int, int, int]

# Where the parts of a pen report sit (Wacom's "protocol IV", a pen without tilt). A value that
# is spread over several bytes is listed from its highest bits down.
ACROSS: Tuple[Bits, ...] = ((0, 0, 2), (1, 0, 7), (2, 0, 7))
DOWN: Tuple[Bits, ...] = ((3, 0, 2), (4, 0, 7), (5, 0, 7))
PRESSURE: Tuple[Bits, ...] = ((6, 0, 7), (3, 2, 1))
PEN_IS_NEAR: Tuple[Bits, ...] = ((0, 6, 1),)
IT_IS_A_PEN: Tuple[Bits, ...] = ((0, 5, 1),)
TIP_PRESSED: Tuple[Bits, ...] = ((3, 3, 1),)
SIDE_PRESSED: Tuple[Bits, ...] = ((3, 4, 1),)
# The top bit of the pressure is sent the other way up: 0 for the upper half.
PRESSURE_TOP_BIT = 0x80


def listening(path: str) -> socket.socket:
    """A Unix socket that listens at path, as QEMU's does with server=on.

    Like QEMU, it takes the place of a socket file that an earlier one left behind. It is made
    under another name and moved to path once it listens, so that nobody finds it half-made
    (there, but refusing connections).
    """
    listener = socket.socket(socket.AF_UNIX)
    listener.bind(path + ".new")
    listener.listen(1)
    os.rename(path + ".new", path)
    return listener


def value_of(data: bytes, parts: Tuple[Bits, ...]) -> int:
    """Put one value of a report together from the runs of bits it is spread over."""
    value = 0
    for index, lowest, count in parts:
        value = value << count | data[index] >> lowest & (1 << count) - 1
    return value


def read_report(data: bytes) -> Optional[Report]:
    """Read seven bytes as a pen report; None if they say that no pen is near the tablet."""
    if not (value_of(data, PEN_IS_NEAR) and value_of(data, IT_IS_A_PEN)):
        return None
    return (
        value_of(data, ACROSS),
        value_of(data, DOWN),
        bool(value_of(data, TIP_PRESSED)),
        bool(value_of(data, SIDE_PRESSED)),
        value_of(data, PRESSURE) ^ PRESSURE_TOP_BIT,
    )


class FakeTabletGuest:
    """The guest's end of the serial port, with the pretend driver reading it."""

    def __init__(
        self,
        path: str,
        display: Optional[fake_vnc.FakeDisplay] = None,
        area: Tuple[float, float, float, float] = AREA,
        drop_every: int = 0,
        listener: Optional[socket.socket] = None,
    ) -> None:
        """Connect to the pretend tablet. The driver is not started yet: see start_driver().

        With a listener (see listening()) the guest's side is the one that listens: the tablet's
        connection is taken from it, waiting up to five seconds for the tablet to connect.
        """
        self.display = display
        self.area = area
        # With N above 0, every Nth report is dropped: it counts here and has no effect.
        self.drop_every = drop_every
        self.arrived = 0
        self.dropped = 0
        self.listener = listener
        if listener is None:
            self.port = socket.socket(socket.AF_UNIX)
            self.port.connect(path)
        else:
            listener.settimeout(5)
            self.port, _address = listener.accept()
        self.port.settimeout(0.05)
        # Every pen report read so far, and every other byte the tablet sent.
        self.reports: List[Report] = []
        self.answers = b""
        self.lock = threading.Lock()
        # Cleared to make the guest stop reading its serial port.
        self.reading = threading.Event()
        self.reading.set()
        self.closed = False
        self.thread = threading.Thread(target=self.read, daemon=True)
        self.thread.start()

    def close(self) -> None:
        """Hang up, as QEMU does when the virtual machine stops. Closing twice does no harm.

        A guest that listens stops listening as well; its socket file stays where it is.
        """
        self.closed = True
        self.reading.set()
        self.thread.join(2)
        self.port.close()
        if self.listener is not None:
            self.listener.close()

    def send(self, data: bytes) -> None:
        """Send bytes to the tablet, as the driver."""
        self.port.sendall(data)

    def answered(self, expected: bytes, within: float = 2.0) -> bool:
        """Wait until the tablet's answers so far end with the expected bytes."""
        deadline = time.monotonic() + within
        while time.monotonic() < deadline:
            with self.lock:
                if self.answers.endswith(expected):
                    return True
            time.sleep(0.005)
        return False

    def start_driver(self) -> None:
        """Say what the real driver was seen to say while Windows starts."""
        for _ in range(5):
            self.send(b"~#")
        self.send(b"\rSP\r")
        self.send(b"\rTS\xc1\r")
        if not self.answered(b"\xa3\x7f\x16\x03\x7f\x7f\x00"):
            raise AssertionError("the tablet did not answer the driver: %r" % self.answers)
        self.send(b"\rST\r")
        self.send(b"SU3\r")
        self.send(b"IT3\r")
        # The tablet has taken all of that in once it has answered one more question.
        self.send(b"\rRE\r")
        if not self.answered(b"96,N,8,0"):
            raise AssertionError("the tablet did not answer the driver: %r" % self.answers)

    def wait_for_reports(self, count: int, within: float = 3.0) -> List[Report]:
        """The reports read so far, once there are at least count of them or time is up."""
        deadline = time.monotonic() + within
        while time.monotonic() < deadline:
            with self.lock:
                if len(self.reports) >= count:
                    break
            time.sleep(0.005)
        with self.lock:
            return list(self.reports)

    def read(self) -> None:
        """Read the serial port until close(): reports seven bytes at a time, answers as text."""
        waiting = b""
        while not self.closed:
            self.reading.wait()
            try:
                data = self.port.recv(4096)
            except socket.timeout:
                continue
            except OSError:
                return
            if not data:
                return
            waiting += data
            while waiting:
                # Only the first byte of a report has its top bit set.
                if not waiting[0] & 0x80:
                    with self.lock:
                        self.answers += waiting[:1]
                    waiting = waiting[1:]
                    continue
                if len(waiting) < 7:
                    break
                packet, waiting = waiting[:7], waiting[7:]
                report = read_report(packet)
                if report is None:
                    with self.lock:
                        self.answers += packet
                else:
                    self.take(report)

    def pixel(self, x: int, y: int) -> fake_vnc.Point:
        """Where on the display's screen the driver shows a point of the tablet."""
        assert self.display is not None
        left, top, right, bottom = self.area
        return (
            int((x - left) * self.display.width // (right - left)),
            int((y - top) * self.display.height // (bottom - top)),
        )

    def take(self, report: Report) -> None:
        """Note one pen report and, with a display, move its arrow as the real driver does."""
        with self.lock:
            self.arrived += 1
            if self.drop_every and self.arrived % self.drop_every == 0:
                self.dropped += 1
                return
            before = self.reports[-1] if self.reports else None
            self.reports.append(report)
        if self.display is None:
            return
        buttons = (1 if report[2] else 0) | (4 if report[3] else 0)
        if before is not None and before[2:4] != report[2:4] and before[:2] != report[:2]:
            # A button changes in the same report as a jump: it changes where the pen was.
            self.display.pen(self.pixel(before[0], before[1]), buttons)
        self.display.pen(self.pixel(report[0], report[1]), buttons)
