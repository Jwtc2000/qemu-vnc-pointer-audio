#!/usr/bin/env python3
"""Pointer-smoothing relay in front of a QEMU guest's loopback VNC display.

Why: the guest has an ordinary (relative) PS/2 mouse. QEMU turns each VNC pointer position into
"moved by dx, dy". Measured on QEMU 11 (software emulation) with a Windows 95 guest: one such move
takes effect for at most 127 pixels, and a move that follows another within a few milliseconds is
lost altogether. (QEMU sends the rest of a large move in further packets; where those are lost, in
the emulated controller or the guest's driver, was not determined.) A tap in a phone viewer is one
big jump, and a finger drag is many moves in quick succession, so the guest pointer ends up
somewhere else ("two pointers drifting apart").

What it does: passes everything through untouched except the viewer's pointer messages, which it
re-sends as steps of at most STEP pixels, GAP seconds apart. Moves the viewer sends faster than
that are merged (only the newest place counts); a button press or release is never merged and
always happens at its own place. Key presses keep their order relative to pointer messages;
requests for the picture are passed on at once. On a viewer's first pointer message the guest
pointer is pushed into the top left corner, so both sides start from the same known place. The
push is as long as the screen the display reports, and never shorter than 1280 x 1024.

The greeting: the relay reads along while the viewer and the display greet each other, to learn
the screen size and to know where the viewer's messages begin. It follows a display with no
password and one with a VNC password. It never needs the password itself: the viewer answers the
display's challenge, and the relay passes both on as they are.

Limits: with any other security type (TLS, SASL), a protocol version other than 3.3, 3.7 or 3.8,
or after a viewer message this relay does not know, the connection is passed through unchanged
and one line on standard error says so. Listens on 127.0.0.1 only; connects to 127.0.0.1 only.

Tablet mode (optional, SMOOTH_TABLET_CONNECT): for a guest that has a driver for a Wacom serial
tablet; Windows 95 with Wacom's own PenPartner driver is the one tried. The relay then also plays
such a tablet on the guest's serial port. The two meet on a Unix socket that QEMU uses as the
guest's serial port: either QEMU listens on it and the relay connects (SMOOTH_TABLET_CONNECT, the
way to prefer), or the relay listens and QEMU connects (SMOOTH_TABLET). Once the guest's driver
has asked for pen reports every pointer message from a viewer goes to the guest as a report that
says where the pointer is, in place of mouse steps: no steps, no push into the corner, nothing to
drift. The left button is the pen's tip, the right button its side switch. Reports go out
SMOOTH_TABLET_GAP seconds apart, and every state that a button press or release depends on goes
out twice: Wacom's driver was measured to drop a report now and then when it follows another
closely, and a real tablet repeats itself all the time. While the guest is not using the tablet
(its driver has not started, or the guest has left a report unread for TABLET_PATIENCE seconds),
pointer messages go to the mouse as before.

Credit: giving an old guest a serial Wacom tablet is QEMU's idea ("-chardev wctablet",
chardev/wctablet.c, by Anatoli Huseu1 and Gerd Hoffmann), and the driver in the guest is Wacom's.
This is a separate implementation of the tablet's side that runs outside QEMU. Taken from that
file, which is under the MIT licence: what the tablet answers to the driver's questions, how the
driver's bytes are cut into commands, and how a position is put into a pen report. Its notice is
further down in this file, where those parts begin, and CREDITS.md lists them one by one. The
layout of a pen report is Wacom's "protocol IV"; its button and pressure bits were learned by
reading the Linux kernel's driver for these tablets, and no code of the kernel's is used here.

Which side listens: prefer SMOOTH_TABLET_CONNECT. Measured on QEMU 11.1: a QEMU that connects
(and re-connects) to the relay's socket stops for good when the relay goes away while the guest
plays sound through a Sound Blaster, and the guest stands still with it. A QEMU that listens
does not. The README has the measurement.

Environment: SMOOTH_LISTEN (default 5910), SMOOTH_TARGET (default 5911), SMOOTH_STEP (110),
SMOOTH_GAP (0.035), SMOOTH_MAX (viewers at once, 8). For tablet mode, one of SMOOTH_TABLET_CONNECT
(path of a Unix socket QEMU listens on) and SMOOTH_TABLET (path of a Unix socket to create and
listen on); neither means no tablet. With either: SMOOTH_TABLET_GAP (0.02), SMOOTH_TABLET_AREA
(the part of the tablet the guest's driver spreads over the screen: left,top,right,bottom).
"""
from __future__ import annotations

import collections
import os
import socket
import stat
import struct
import sys
import threading
import time
from typing import Deque, NamedTuple, Optional, Tuple, Union

LISTEN = int(os.environ.get("SMOOTH_LISTEN", "5910"))
TARGET = int(os.environ.get("SMOOTH_TARGET", "5911"))
STEP = int(os.environ.get("SMOOTH_STEP", "110"))
GAP = float(os.environ.get("SMOOTH_GAP", "0.035"))
MAX = int(os.environ.get("SMOOTH_MAX", "8"))
TABLET = os.environ.get("SMOOTH_TABLET", "")
TABLET_CONNECT = os.environ.get("SMOOTH_TABLET_CONNECT", "")
TABLET_GAP = float(os.environ.get("SMOOTH_TABLET_GAP", "0.02"))
TABLET_AREA = os.environ.get("SMOOTH_TABLET_AREA", "167.9,166.1,4872.9,3613.0")

# The push into the corner starts at least this far out: enough for a screen of 1280 x 1024, also
# when the display reported a smaller one (a guest that was still starting up, for example).
HOME_FROM = (1279, 1023)
# Seconds the viewer and the display get for each part of the VNC greeting.
HANDSHAKE_TIMEOUT = 15
# Clipboard text above this size ends the interpreting (QEMU's own limit is 1 MiB).
CUT_MAX = 1 << 20
# Waiting input messages per viewer before its reader pauses.
QUEUE_MAX = 2000

# Protocol versions a viewer can ask for. In the old ones the display decides how the viewer
# signs in; in the newer ones it lists what it offers and the viewer picks.
DISPLAY_DECIDES = (b"RFB 003.003", b"RFB 003.004", b"RFB 003.005")
VIEWER_PICKS = (b"RFB 003.007", b"RFB 003.008")
# The two ways of signing in (security types) this relay can follow.
NO_PASSWORD = 1
VNC_PASSWORD = 2

# Message types a VNC viewer sends (RFB protocol), and the two QEMU adds under type 255.
SET_PIXEL_FORMAT = 0
SET_ENCODINGS = 2
UPDATE_REQUEST = 3
KEY_EVENT = 4
POINTER_EVENT = 5
CLIENT_CUT_TEXT = 6
CONTINUOUS_UPDATES = 150
CLIENT_FENCE = 248
SET_DESKTOP_SIZE = 251
QEMU_MESSAGE = 255
QEMU_EXTENDED_KEY = 0
QEMU_AUDIO = 1

# The buttons in a viewer's pointer message that the pretend tablet passes on.
LEFT_BUTTON = 1
RIGHT_BUTTON = 4

# ---- Taken from QEMU's chardev/wctablet.c
#
# TABLET_MODEL, TABLET_LINE and the number in COMMAND_MAX are copied from that file.
# answer_to_ts(), Tablet.heard(), Tablet.command() and the six position bytes of pen_report()
# follow it (CREDITS.md says how, piece by piece). Nothing else in this file is from QEMU. That
# file's own notice, which has to travel with what was taken:
#
#   QEMU Wacom Penpartner serial tablet emulation
#
#   Copyright (c) 2016 Anatoli Huseu1
#   Copyright (c) 2016,17 Gerd Hoffmann
#
#   Permission is hereby granted, free of charge, to any person obtaining a copy
#   of this software and associated documentation files (the "Software"), to
#   deal in the Software without restriction, including without limitation
#   the rights to use, copy, modify, merge, publish, distribute, sublicense,
#   and/or sell copies of the Software, and to permit persons to whom the
#   Software is furnished to do so, subject to the following conditions:
#
#   The above copyright notice and this permission notice shall be included in
#   all copies or substantial portions of the Software.
#
#   THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
#   IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
#   FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL
#   THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
#   LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM
#   OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN
#   THE SOFTWARE.
#
# ---- End of QEMU's notice

# What the pretend tablet says about itself when the guest's driver asks: its model (a Wacom
# PenPartner) and its line settings. Both as QEMU's wctablet answers them.
TABLET_MODEL = b"~#CT-0045R,V1.3-5,"
TABLET_LINE = b"96,N,8,0"
# Seconds the guest gets to read a pen report. After that it counts as not using the tablet, and
# pointer messages go to the mouse until it has read what is waiting.
TABLET_PATIENCE = 2.0
# Seconds between two tries to connect to a socket QEMU listens on (SMOOTH_TABLET_CONNECT).
TABLET_RETRY = 1.0
# Seconds between two looks at whether the guest has read the report before.
TABLET_POLL = 0.002
# More than this from the guest's driver without the end of a command is thrown away. The number
# is the one QEMU's wctablet names as the longest command.
COMMAND_MAX = 60

# A part of the tablet's surface, in the tablet's own units: left, top, right, bottom.
Area = Tuple[float, float, float, float]
# What one pen report says: where the pen is (tablet units), tip pressed, side switch pressed.
Pen = Tuple[int, int, bool, bool]

# One place for each viewer that may be connected at the same time.
slots = threading.BoundedSemaphore(max(MAX, 1))


class PointerItem(NamedTuple):
    """A pointer message waiting to be sent to the display."""

    mask: int
    x: int
    y: int
    # True when the buttons are the same as in the message queued before it.
    plain_move: bool


class RawItem(NamedTuple):
    """Bytes waiting to be sent to the display unchanged, in order with the pointer messages."""

    data: bytes


def note(message: str) -> None:
    """Write one line to standard error (the journal, when run as a service)."""
    sys.stderr.write("vnc_pointer_relay: %s\n" % message)
    sys.stderr.flush()


def receive(source: socket.socket, count: int) -> bytes:
    """Read exactly count bytes from a socket."""
    data = bytearray()
    while len(data) < count:
        part = source.recv(min(count - len(data), 65536))
        if not part:
            raise EOFError
        data += part
    return bytes(data)


def pipe(source: socket.socket, destination: socket.socket) -> None:
    """Copy bytes one way until either side ends, then shut both sockets down."""
    try:
        while True:
            data = source.recv(65536)
            if not data:
                break
            destination.sendall(data)
    except OSError:
        pass
    finally:
        for sock in (source, destination):
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass


def unread(port: socket.socket) -> int:
    """How much of what was sent on a Unix socket the other side has not read yet; 0 for none.

    Linux can tell. Where it cannot be asked, the answer is 0: everything counts as read. So
    it is for a socket that has been closed (asking one is a ValueError, not an OSError).
    """
    try:
        import fcntl
        import termios

        waiting: int = struct.unpack("i", fcntl.ioctl(port, termios.TIOCOUTQ, bytes(4)))[0]
    except (ImportError, AttributeError, OSError, ValueError):
        return 0
    return waiting


def pen_report(x: int, y: int, tip: bool, side: bool) -> bytes:
    """One pen report in Wacom's "protocol IV": seven bytes, only the first with its top bit set.

    The pen is always reported as near the tablet. A tip that is not pressed is sent with the
    lowest pressure there is, a pressed one with the highest and as button 1; the side switch is
    button 2. Positions take 16 bits each, in the tablet's own units.

    The start byte and the split of each position over three bytes (2 + 7 + 7 bits) are written
    as QEMU's wctablet writes them. The button and pressure bits are not in that file.
    """
    x = min(max(x, 0), 0xFFFF)
    y = min(max(y, 0), 0xFFFF)
    first = 0x80 | 0x40 | 0x20 | x >> 14  # a report starts; the pen is near; it is a pen
    fourth = y >> 14
    pressure = 0x40  # the lowest pressure: the sign bit is sent flipped
    if tip:
        first |= 0x08 | 0x04  # a button is pressed; the lowest bit of the pressure
        fourth |= 0x08 | 0x04  # button 1; the next bit of the pressure
        pressure = 0x3F  # the highest pressure
    if side:
        first |= 0x08
        fourth |= 0x10  # button 2
    return bytes([first, x >> 7 & 127, x & 127, fourth, y >> 7 & 127, y & 127, pressure])


def answer_to_ts(code: int) -> bytes:
    """What the tablet answers to the command TS and one byte, worked out as QEMU's wctablet does.

    What the command asks is not documented anywhere that was found; Wacom's Windows 95 driver
    sends it once while it starts.
    """
    high = 0x7F if code & 0x80 else 0x7E
    mixed = ((code >> 4 & 0x7) ^ 0x5) << 4 | ((code & 0xF) ^ 0x7)
    return bytes([0xA3, high, mixed, 0x03, 0x7F, 0x7F, 0x00])


def tablet_area(text: str) -> Area:
    """Read SMOOTH_TABLET_AREA: four numbers, left,top,right,bottom, in the tablet's units."""
    try:
        left, top, right, bottom = (float(part) for part in text.split(","))
    except ValueError:
        sys.exit("vnc_pointer_relay: SMOOTH_TABLET_AREA needs four numbers: left,top,right,bottom")
    if right <= left or bottom <= top:
        sys.exit("vnc_pointer_relay: SMOOTH_TABLET_AREA: right and bottom must be the larger ones")
    return (left, top, right, bottom)


class Tablet:
    """A pretend Wacom PenPartner on the guest's serial port: one, shared by all viewers.

    QEMU hands one connection of a Unix socket to the guest as a serial port: the one it makes to
    the socket this listens on (listen), or the one this makes to a socket QEMU listens on
    (connect). The guest's driver asks what is there, is answered, and then asks for pen
    reports (the command ST). From then on report() turns a viewer's pointer message into
    reports of where the pen is and which of its buttons are pressed.

    Measured with Wacom's Windows 95 driver: now and then a report has no effect, more often
    the closer it follows the one before (the press of 27 taps in 100 with 4 ms between the
    reports, of 5 in 100 with 8 ms, of 6 in 750 with 12 ms), and nothing tells the tablet. A
    real tablet repeats where the pen is many times a second, so one lost report costs it
    nothing. This one says a thing twice where it matters: see report() and confirm().
    """

    def __init__(self, area: Area, gap: float) -> None:
        """Remember the settings; nothing is connected yet."""
        # The part of the tablet the guest's driver spreads over the whole screen.
        self.area = area
        # Seconds between two reports, at least.
        self.gap = gap
        # Guards everything below. Held only for a moment, never while waiting.
        self.lock = threading.Lock()
        # One viewer's pointer message at a time is turned into reports.
        self.turn = threading.Lock()
        # QEMU's connection, which is the guest's serial port; None while there is none.
        self.port: Optional[socket.socket] = None
        # True from the driver's ST until its SP, or until QEMU's connection ends.
        self.started = False
        # True while the guest has left a report unread for TABLET_PATIENCE seconds.
        self.deaf = False
        # The last report sent since the driver asked for reports; None before the first.
        self.pen: Optional[Pen] = None
        # How many times in a row that report has been sent.
        self.times = 0
        self.last_sent = 0.0
        # The viewer whose pointer message the pen followed last.
        self.holder: object = None
        # True when that viewer went back to the mouse with a button of the pen pressed. The
        # button is then let go where the pen is, before the pen is reported anywhere else.
        self.lapsed = False
        # What the driver has sent that is not a whole command yet.
        self.partial = b""
        # Set to make connect()'s thread give up: it then neither tries nor connects again.
        self.closing = threading.Event()

    # ---- The guest's side

    def listen(self, path: str) -> None:
        """Create the Unix socket for QEMU to connect to, and serve it on a thread of its own.

        The socket file is for this user only (QEMU run by root, as on Proxmox VE, gets in too).
        A socket file that an earlier run left behind is replaced; one that something still
        listens on is an error, and so is one that cannot be asked (it may be in use).
        """
        try:
            left_behind = stat.S_ISSOCK(os.stat(path).st_mode)
        except FileNotFoundError:
            left_behind = False
        if left_behind:
            probe = socket.socket(socket.AF_UNIX)
            try:
                probe.connect(path)
            except ConnectionRefusedError:
                # Nothing listens on it any more.
                os.unlink(path)
            except OSError as error:
                sys.exit("vnc_pointer_relay: cannot tell if %s is in use: %s" % (path, error))
            else:
                sys.exit("vnc_pointer_relay: something already listens on %s" % path)
            finally:
                probe.close()
        listener = socket.socket(socket.AF_UNIX)
        usual = os.umask(0o177)
        try:
            listener.bind(path)
        except OSError as error:
            listener.close()
            sys.exit("vnc_pointer_relay: cannot create the socket %s: %s" % (path, error))
        finally:
            os.umask(usual)
        listener.listen(1)
        note("tablet: listening on %s. If QEMU is told to connect to it again and again"
             " (reconnect-ms), do not stop this relay while the guest runs: see \"Which side"
             " listens\" in the README" % path)
        threading.Thread(target=self.serve, args=(listener,), daemon=True).start()

    def serve(self, listener: socket.socket) -> None:
        """Take QEMU's connections one after the other and read what the guest's driver sends."""
        while True:
            try:
                port, _address = listener.accept()
            except OSError as error:
                note("tablet: accept failed: %s" % error)
                time.sleep(1)
                continue
            self.attend(port)

    def connect(self, path: str) -> threading.Thread:
        """Connect to a Unix socket that QEMU listens on, on a thread of its own.

        Nothing is created here: the socket file is QEMU's, and so is the say over who may open
        it. That QEMU has not started yet is the usual case and no error. The thread is handed
        back for a caller that wants to wait for its end (see closing).
        """
        thread = threading.Thread(target=self.stay_connected, args=(path,), daemon=True)
        thread.start()
        return thread

    def stay_connected(self, path: str) -> None:
        """Connect to QEMU's socket, read what the guest's driver sends, and connect again.

        While there is nothing to connect to (the virtual machine is not running, or its socket
        may not be opened yet) this tries again every TABLET_RETRY seconds and says why once.
        It waits as long after a connection that ended, so that another end which takes every
        connection and drops it at once is not tried without a pause.
        """
        said = ""
        while not self.closing.is_set():
            port = socket.socket(socket.AF_UNIX)
            try:
                port.connect(path)
            except OSError as error:
                port.close()
                why = error.strerror or str(error)
                if why != said:
                    note("tablet: no connection to QEMU's socket %s yet (%s); trying again every"
                         " %g s" % (path, why, TABLET_RETRY))
                    said = why
            else:
                said = ""
                self.attend(port)
            self.closing.wait(TABLET_RETRY)

    def attend(self, port: socket.socket) -> None:
        """Read what the guest's driver sends over one connection, until that connection ends."""
        self.connected(port)
        try:
            while True:
                data = port.recv(4096)
                if not data:
                    break
                self.heard(data)
        except OSError:
            pass
        self.gone(port)

    def connected(self, port: socket.socket) -> None:
        """QEMU and this are connected: the guest has a serial port with this tablet on it."""
        with self.lock:
            note("tablet: QEMU connected; waiting for the guest's driver to ask for pen reports")
            self.port = port
            self.started = False
            self.deaf = False
            self.pen = None
            self.times = 0
            self.lapsed = False
            self.partial = b""

    def gone(self, port: socket.socket) -> None:
        """QEMU's connection has ended (the virtual machine stopped, for example).

        The socket is closed with the lock held, so that a report on its way out at this moment
        does not find it closed.
        """
        with self.lock:
            try:
                port.close()
            except OSError:
                pass
            note("tablet: QEMU's connection ended; pointer moves go to the mouse")
            if self.port is port:
                self.port = None
                self.started = False

    def say(self, data: bytes) -> bool:
        """Send bytes to the guest without ever waiting for it. The caller holds self.lock.

        Returns False when they could not be sent, or not whole.
        """
        if self.port is None:
            return False
        try:
            return self.port.send(data, socket.MSG_DONTWAIT) == len(data)
        except OSError:
            return False

    def heard(self, data: bytes) -> None:
        """Take in what the guest's driver sent, and act on every command that is complete.

        "~#" asks for the model and has no end of line. Every other command ends with one.
        This way of cutting the bytes into commands follows QEMU's wctablet.
        """
        with self.lock:
            self.partial += data
            while self.partial:
                if self.partial[:1] in (b"@", b"\r", b"\n"):
                    self.partial = self.partial[1:]
                    continue
                if self.partial.startswith(b"~#"):
                    self.partial = self.partial[2:]
                    self.say(TABLET_MODEL)
                    continue
                ends = [self.partial.find(b"\r"), self.partial.find(b"\n")]
                ends = [at for at in ends if at >= 0]
                if not ends:
                    if len(self.partial) > COMMAND_MAX:
                        self.partial = b""
                    return
                command = self.partial[:min(ends)]
                self.partial = self.partial[min(ends) + 1:]
                self.command(command)

    def command(self, command: bytes) -> None:
        """Act on one command from the guest's driver. The caller holds self.lock.

        ST starts the pen reports and SP stops them; RE asks for the line settings; TS and one
        byte is answered as QEMU's wctablet answers it. Anything else (the Windows 95 driver
        also sends SU and IT, which set how often a real tablet reports) needs no answer.
        """
        if command == b"ST":
            if not self.started:
                note("tablet: the guest's driver asked for pen reports; pointer moves go to it")
            self.started = True
            self.deaf = False
            self.pen = None
            self.times = 0
            self.lapsed = False
        elif command == b"SP":
            if self.started:
                note("tablet: the guest's driver stopped the pen reports")
            self.started = False
        elif command == b"RE":
            self.say(TABLET_LINE)
        elif command[:2] == b"TS" and len(command) == 3:
            self.say(answer_to_ts(command[2]))

    # ---- The viewers' side

    def ready(self) -> bool:
        """Whether the guest is using the tablet right now. The caller holds self.lock."""
        if self.port is None or not self.started:
            return False
        if self.deaf:
            if unread(self.port):
                return False
            self.deaf = False
            note("tablet: the guest reads its serial port again; pointer moves go to the tablet")
        return True

    def in_use(self) -> bool:
        """Whether a pointer message would go to the tablet right now."""
        with self.lock:
            return self.ready()

    def place(self, screen: Tuple[int, int], x: int, y: int) -> Tuple[int, int]:
        """The point on the tablet that the guest's driver shows at pixel x, y of the screen.

        The driver spreads self.area evenly over the screen, so the middle of a pixel is aimed at.
        """
        width, height = screen
        left, top, right, bottom = self.area
        across = left + (min(max(x, 0), width - 1) + 0.5) * (right - left) / width
        down = top + (min(max(y, 0), height - 1) + 0.5) * (bottom - top) / height
        return (round(across), round(down))

    def report(
        self, screen: Tuple[int, int], mask: int, x: int, y: int, who: object = None
    ) -> bool:
        """Turn one pointer message from a viewer (who) into pen reports for the guest.

        A plain move is one report. Where a button changes, the pen is first reported at that
        place with the buttons as they were, and then with the buttons as they are now, each of
        the two twice. The first is needed because the Windows 95 driver takes a press or
        release that comes with a jump at the place the pen had before the jump; the repeats,
        because it may drop any one report (see the class).

        A press from before the mouse took over (see lapse()) is let go first, where the pen
        was: reported at the new place it would be a drag that nobody made.

        Returns False when the guest is not using the tablet, or stopped reading it while this
        was sent. The caller then moves the mouse instead.
        """
        if screen[0] < 1 or screen[1] < 1:
            return False
        across, down = self.place(screen, x, y)
        tip, side = bool(mask & LEFT_BUTTON), bool(mask & RIGHT_BUTTON)
        with self.turn:
            with self.lock:
                if not self.ready():
                    return False
                before = self.pen
                lapsed = self.lapsed
                self.holder = who
            if lapsed and before is not None:
                before = (before[0], before[1], False, False)
                if not self.send_twice(before):
                    return False
            held = (before[2], before[3]) if before is not None else (False, False)
            if held != (tip, side):
                if not self.send_twice((across, down, held[0], held[1])):
                    return False
                return self.send_twice((across, down, tip, side))
            if before is None or (before[0], before[1]) != (across, down):
                return self.send((across, down, tip, side))
            return True

    def send_twice(self, pen: Pen) -> bool:
        """Send a report until it has gone out twice in a row. The caller holds self.turn."""
        with self.lock:
            already = self.times if self.pen == pen else 0
        for _ in range(max(2 - already, 0)):
            if not self.send(pen):
                return False
        return True

    def send(self, pen: Pen) -> bool:
        """Send one pen report, once the guest has read the report before it.

        The caller holds self.turn. Returns False if the tablet went out of use meanwhile, or if
        the guest did not read for TABLET_PATIENCE seconds: it then counts as not using the
        tablet until it has read what is waiting.
        """
        give_up = time.monotonic() + TABLET_PATIENCE
        while True:
            with self.lock:
                port = self.port
                if port is None or not self.started:
                    return False
                now = time.monotonic()
                waiting = unread(port) > 0
                pause = TABLET_POLL if waiting else self.last_sent + self.gap - now
                if pause <= 0:
                    sent = self.say(pen_report(*pen))
                    if sent:
                        # Only what really went out is remembered as said.
                        self.times = self.times + 1 if pen == self.pen else 1
                        self.pen = pen
                        self.lapsed = self.lapsed and (pen[2] or pen[3])
                    self.last_sent = time.monotonic()
                    return sent
                if waiting and now >= give_up:
                    self.deaf = True
                    note(
                        "tablet: the guest is not reading its serial port; pointer moves go to "
                        "the mouse until it does"
                    )
                    return False
            time.sleep(pause)

    def confirm(self) -> None:
        """Say the last report once more, if it has only been said once.

        For when a viewer's messages pause after a plain move: should the driver have dropped
        that report, the guest's pointer would otherwise rest one move short.
        """
        with self.turn:
            with self.lock:
                pen = self.pen
                if pen is None or self.times >= 2 or not self.ready():
                    return
            self.send(pen)

    def release(self, who: object = None) -> None:
        """Let go of the pen's buttons where the pen is: for a viewer (who) that left holding one.

        Nothing happens if the pen has followed another viewer since: the button is that one's.
        If the guest is not reading the tablet now, report() lets go for this viewer later.
        """
        with self.turn:
            with self.lock:
                pen = self.pen
                if pen is None or not (pen[2] or pen[3]) or self.holder is not who:
                    return
                # Stays set until a report without a button has gone out: see send().
                self.lapsed = True
                if not self.ready():
                    return
            self.send_twice((pen[0], pen[1], False, False))

    def lapse(self, who: object = None) -> None:
        """A viewer (who) goes back to the mouse: a button it holds on the pen is held no more.

        The guest is not reading the tablet at this moment, so it cannot be told now. report()
        tells it, before anything else, once the guest uses the tablet again.
        """
        with self.lock:
            pen = self.pen
            if pen is not None and (pen[2] or pen[3]) and self.holder is who:
                self.lapsed = True


# The pretend tablet, when SMOOTH_TABLET_CONNECT or SMOOTH_TABLET is set; main() creates it.
tablet: Optional[Tablet] = None


class Viewer:
    """One viewer connection.

    The reader (run) follows the greeting and then parses the viewer's messages. The sender
    thread delivers pointer and key messages in order, pacing the pointer. Everything else is
    passed on by the reader at once. What the display sends goes to the viewer untouched.

    With a pretend tablet that the guest is using, pointer messages go to that instead of to the
    display; see pointer().
    """

    def __init__(
        self, viewer: socket.socket, display: socket.socket, pen_tablet: Optional[Tablet] = None
    ) -> None:
        """Set up the queue between the reader and the sender thread."""
        self.viewer = viewer
        self.display = display
        self.tablet = pen_tablet
        # True when this viewer's last pointer message went to the tablet, not to the mouse.
        self.by_pen = False
        # One writer at a time on the display socket.
        self.write_lock = threading.Lock()
        # Guards the queue and the flags below; notified whenever one of them changes.
        self.changed = threading.Condition()
        self.items: Deque[Union[PointerItem, RawItem]] = collections.deque()
        # The buttons as they will be after everything queued so far.
        self.queued_mask = 0
        self.sending = False
        self.done = False
        # The size of the screen, as the display reported it in the greeting.
        self.screen = (0, 0)
        # The sender's view of the guest: whether its pointer has been put in the corner yet,
        # where it is, which buttons are down, and when the last pointer message went out.
        self.homed = False
        self.pos = (0, 0)
        self.mask = 0
        self.last_sent = 0.0

    def read(self, count: int) -> bytes:
        """Read exactly count bytes from the viewer."""
        return receive(self.viewer, count)

    def send(self, data: bytes) -> None:
        """Send bytes to the display."""
        with self.write_lock:
            self.display.sendall(data)

    # ---- The queue, as the reader uses it

    def wait_for_room(self) -> None:
        """Wait while the queue is full. The caller holds self.changed."""
        while len(self.items) >= QUEUE_MAX and not self.done:
            self.changed.wait()

    def put_pointer(self, mask: int, x: int, y: int) -> None:
        """Queue a pointer message, merging it into a waiting plain move if it is one too."""
        with self.changed:
            self.wait_for_room()
            plain_move = mask == self.queued_mask
            last = self.items[-1] if self.items else None
            if plain_move and isinstance(last, PointerItem) and last.plain_move:
                # The newest place replaces the waiting plain move.
                self.items[-1] = PointerItem(mask, x, y, True)
            else:
                self.items.append(PointerItem(mask, x, y, plain_move))
            self.queued_mask = mask
            self.changed.notify_all()

    def put_raw(self, data: bytes) -> None:
        """Queue bytes that must keep their place among the pointer messages."""
        with self.changed:
            self.wait_for_room()
            self.items.append(RawItem(data))
            self.changed.notify_all()

    def drain(self) -> None:
        """Wait until everything queued has been sent."""
        with self.changed:
            while (self.items or self.sending) and not self.done:
                self.changed.wait()

    def finish(self) -> None:
        """Mark the connection as over and wake everyone who is waiting."""
        with self.changed:
            self.done = True
            self.changed.notify_all()

    # ---- The sender thread

    def sender(self) -> None:
        """Deliver the queued items in order until the connection is over."""
        try:
            while True:
                with self.changed:
                    while not self.items and not self.done:
                        self.changed.wait()
                    if self.done:
                        return
                    item = self.items.popleft()
                    self.sending = True
                    self.changed.notify_all()
                if isinstance(item, RawItem):
                    self.send(item.data)
                else:
                    self.pointer(item.mask, item.x, item.y)
                with self.changed:
                    self.sending = False
                    quiet = not self.items
                    self.changed.notify_all()
                if quiet and self.by_pen and self.tablet is not None:
                    # Nothing more is waiting: say where the pen is once more (see confirm()).
                    self.tablet.confirm()
        except OSError:
            pass
        finally:
            self.finish()
            if self.tablet is not None and self.by_pen and self.mask & (LEFT_BUTTON | RIGHT_BUTTON):
                # The viewer left with a button held on the pen: let go of it.
                self.tablet.release(self)

    def send_pointer(self, mask: int, x: int, y: int) -> None:
        """Send one pointer message, no sooner than GAP seconds after the one before."""
        wait = self.last_sent + GAP - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        self.send(struct.pack(">BBHH", POINTER_EVENT, mask, x, y))
        self.last_sent = time.monotonic()

    def home(self) -> None:
        """Push the guest pointer into the top left corner, wherever it is now.

        One message says "the pointer is far out to the bottom right"; the steps from there to
        0, 0 then move the guest pointer up and left by at least a whole screen.
        """
        width, height = self.screen
        far_out = (max(HOME_FROM[0], width - 1), max(HOME_FROM[1], height - 1))
        self.send_pointer(0, *far_out)
        self.pos = far_out
        self.glide(0, 0, 0)
        self.homed = True

    def glide(self, mask: int, x: int, y: int) -> None:
        """Move from the current place to (x, y) in steps of at most STEP pixels."""
        from_x, from_y = self.pos
        longest = max(abs(x - from_x), abs(y - from_y), 1)
        steps = -(-longest // STEP)  # divided, rounded up
        for i in range(1, steps + 1):
            step_x = from_x + (x - from_x) * i // steps
            step_y = from_y + (y - from_y) * i // steps
            self.send_pointer(mask, step_x, step_y)
        self.pos = (x, y)

    def pointer(self, mask: int, x: int, y: int) -> None:
        """Deliver one pointer message from the viewer.

        To the pretend tablet, if there is one and the guest is using it: the guest is then told
        where the pointer is, and the mouse is left alone. Otherwise to the mouse, as paced steps.
        """
        if self.tablet is not None and self.tablet.in_use():
            if self.mask and not self.by_pen:
                # A button is still held on the mouse: let go of it there, where the mouse is.
                self.send_pointer(0, *self.pos)
                self.mask = 0
            if self.tablet.report(self.screen, mask, x, y, self):
                self.by_pen = True
                self.mask = mask
                # The mouse was not moved, so where the guest would put it next is not known.
                self.homed = False
                return
            # The guest stopped reading part of the way: the pen may have moved the pointer
            # already, and may be left with a button pressed.
            self.homed = False
            self.tablet.lapse(self)
        if self.by_pen:
            # Back to the mouse, which has no button held. One held on the pen is held no more.
            self.by_pen = False
            self.mask = 0
            if self.tablet is not None:
                self.tablet.lapse(self)
        if not self.homed:
            # The viewer's first pointer message.
            self.home()
        moved = (x, y) != self.pos
        if moved:
            # Travel with the buttons as they were; the last step is (x, y).
            self.glide(self.mask, x, y)
        if mask != self.mask or not moved:
            self.send_pointer(mask, x, y)
        self.mask = mask

    # ---- The reader

    def to_viewer(self, count: int) -> bytes:
        """Pass the next count bytes of the greeting from the display to the viewer."""
        data = receive(self.display, count)
        self.viewer.sendall(data)
        return data

    def to_display(self, count: int) -> bytes:
        """Pass the next count bytes of the greeting from the viewer to the display."""
        data = self.read(count)
        self.send(data)
        return data

    def unsmoothed(self, why: str) -> bool:
        """Say why this connection is passed through as it is. Returns False, for greet()."""
        note("%s: passing this connection through without smoothing" % why)
        return False

    def greeting(self) -> bool:
        """Pass the VNC greeting between the viewer and the display, reading along.

        Returns True when the viewer's messages can be interpreted from here on. Returns False
        when they cannot; the caller then passes the rest of the connection through unchanged.
        Either way, every byte read here has been passed on.
        """
        for sock in (self.viewer, self.display):
            sock.settimeout(HANDSHAKE_TIMEOUT)
        try:
            return self.greet()
        finally:
            for sock in (self.viewer, self.display):
                sock.settimeout(None)

    def greet(self) -> bool:
        """The greeting itself, part by part in the order the two sides speak; see greeting()."""
        if not self.to_viewer(12).startswith(b"RFB "):
            return self.unsmoothed("the display did not answer as a VNC display")
        version = self.to_display(12)[:11]
        if version in VIEWER_PICKS:
            count = self.to_viewer(1)[0]
            if count == 0:
                return self.unsmoothed("the display refused the connection")
            offered = self.to_viewer(count)
            security = self.to_display(1)[0]
            if security not in offered:
                return self.unsmoothed("the viewer chose security type %d, not on offer" % security)
            # With no password, only version 3.8 has the display say "accepted".
            verdict_follows = security != NO_PASSWORD or version == b"RFB 003.008"
        elif version in DISPLAY_DECIDES:
            security = struct.unpack(">I", self.to_viewer(4))[0]
            if security == 0:
                return self.unsmoothed("the display refused the connection")
            verdict_follows = security != NO_PASSWORD
        else:
            return self.unsmoothed("the viewer asked for protocol version %r" % version)
        if security == VNC_PASSWORD:
            self.to_viewer(16)  # the display's challenge
            self.to_display(16)  # the viewer's answer, worked out from its password
        elif security != NO_PASSWORD:
            return self.unsmoothed("security type %d is not one this relay can follow" % security)
        if verdict_follows and self.to_viewer(4) != bytes(4):
            return self.unsmoothed("the display turned the viewer away (wrong password?)")
        self.to_display(1)  # the "shared" flag
        # The display's description of itself starts with the width and height of its screen.
        width, height = struct.unpack(">HH", self.to_viewer(4))
        self.screen = (width, height)
        return True

    def forward_message(self) -> Optional[Tuple[bytes, str]]:
        """Read one message from the viewer and pass it on.

        Returns None normally. For a message the relay does not know, returns the bytes read so
        far and a description of it, and the caller stops interpreting.
        """
        head = self.read(1)
        kind = head[0]
        if kind == POINTER_EVENT:
            mask, x, y = struct.unpack(">BHH", self.read(5))
            self.put_pointer(mask, x, y)
        elif kind == KEY_EVENT:
            # Queued, so that it keeps its place among the pointer messages.
            self.put_raw(head + self.read(7))
        elif kind == UPDATE_REQUEST:
            self.send(head + self.read(9))
        elif kind == SET_PIXEL_FORMAT:
            self.send(head + self.read(19))
        elif kind == SET_ENCODINGS:
            fixed = self.read(3)
            count = struct.unpack(">H", fixed[1:])[0]
            self.send(head + fixed + self.read(4 * count))
        elif kind == CLIENT_CUT_TEXT:
            fixed = self.read(7)
            length = abs(struct.unpack(">i", fixed[3:])[0])
            if length > CUT_MAX:
                return head + fixed, "clipboard text of %d bytes" % length
            # Queued: a paste is this message followed by key presses.
            self.put_raw(head + fixed + self.read(length))
        elif kind == CONTINUOUS_UPDATES:
            self.send(head + self.read(9))
        elif kind == CLIENT_FENCE:
            fixed = self.read(8)
            self.send(head + fixed + self.read(fixed[7]))
        elif kind == SET_DESKTOP_SIZE:
            fixed = self.read(7)
            self.send(head + fixed + self.read(16 * fixed[5]))
        elif kind == QEMU_MESSAGE:
            sub = self.read(1)
            if sub[0] == QEMU_EXTENDED_KEY:
                self.put_raw(head + sub + self.read(10))
            elif sub[0] == QEMU_AUDIO:
                operation = self.read(2)
                # Only "set the format" (2) carries more: sample format, channels, frequency.
                more = self.read(6) if operation == b"\0\2" else b""
                self.send(head + sub + operation + more)
            else:
                return head + sub, "QEMU message 255/%d" % sub[0]
        else:
            return head, "message type %d" % kind
        return None

    def run(self) -> None:
        """Follow the greeting, then read and pass on the viewer's messages to the end."""
        smoothing = self.greeting()
        # From here on, everything the display sends goes to the viewer on a thread of its own.
        threading.Thread(target=pipe, args=(self.display, self.viewer), daemon=True).start()
        if not smoothing:
            pipe(self.viewer, self.display)
            return
        threading.Thread(target=self.sender, daemon=True).start()
        unknown: Optional[Tuple[bytes, str]] = None
        while unknown is None:
            unknown = self.forward_message()
        # A message this relay does not know: deliver what is waiting, then pass the rest of the
        # connection through as it comes.
        rest, why = unknown
        note(
            "%s from the viewer is not understood: passing this connection through without "
            "smoothing from here" % why
        )
        self.drain()
        self.finish()
        self.send(rest)
        pipe(self.viewer, self.display)


def serve(viewer: socket.socket) -> None:
    """Handle one viewer connection from start to finish, then free its place."""
    display: Optional[socket.socket] = None
    session: Optional[Viewer] = None
    try:
        try:
            display = socket.create_connection(("127.0.0.1", TARGET), 5)
        except OSError:
            return
        for sock in (viewer, display):
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
        session = Viewer(viewer, display, tablet)
        session.run()
    except (EOFError, OSError, struct.error):
        pass
    except Exception as error:  # a bug: say so instead of dying silently
        note("connection ended by an unexpected error: %r" % (error,))
    finally:
        if session:
            session.finish()
        # Shut down before closing: close alone leaves the other thread's recv, and with it the
        # connection, alive.
        for opened in (viewer, display):
            if opened is None:
                continue
            try:
                opened.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                opened.close()
            except OSError:
                pass
        slots.release()


def accept_viewers(listener: socket.socket) -> None:
    """Accept viewers for ever, each on a thread of its own, at most MAX at once."""
    while True:
        try:
            viewer, _address = listener.accept()
        except OSError as error:
            note("accept failed: %s" % error)
            time.sleep(1)
            continue
        if not slots.acquire(blocking=False):
            note("more than %d viewers at once: connection refused" % MAX)
            viewer.close()
            continue
        try:
            threading.Thread(target=serve, args=(viewer,), daemon=True).start()
        except RuntimeError as error:
            note("could not start a thread: %s" % error)
            viewer.close()
            slots.release()


def main() -> None:
    """Check the settings, listen on the loopback address and serve viewers."""
    global tablet
    if STEP < 1 or STEP > 127 or GAP < 0:
        sys.exit("vnc_pointer_relay: SMOOTH_STEP must be 1 to 127 and SMOOTH_GAP 0 or more")
    if TABLET_GAP < 0:
        sys.exit("vnc_pointer_relay: SMOOTH_TABLET_GAP must be 0 or more")
    if TABLET and TABLET_CONNECT:
        sys.exit("vnc_pointer_relay: set SMOOTH_TABLET_CONNECT or SMOOTH_TABLET, not both")
    area = tablet_area(TABLET_AREA)
    listener = socket.socket()
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind(("127.0.0.1", LISTEN))
    listener.listen(8)
    if TABLET_CONNECT:
        tablet = Tablet(area, TABLET_GAP)
        tablet.connect(TABLET_CONNECT)
    elif TABLET:
        tablet = Tablet(area, TABLET_GAP)
        tablet.listen(TABLET)
    accept_viewers(listener)


if __name__ == "__main__":
    main()
