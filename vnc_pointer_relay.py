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

Environment: SMOOTH_LISTEN (default 5910), SMOOTH_TARGET (default 5911), SMOOTH_STEP (110),
SMOOTH_GAP (0.035), SMOOTH_MAX (viewers at once, 8).
"""
from __future__ import annotations

import collections
import os
import socket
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


class Viewer:
    """One viewer connection.

    The reader (run) follows the greeting and then parses the viewer's messages. The sender
    thread delivers pointer and key messages in order, pacing the pointer. Everything else is
    passed on by the reader at once. What the display sends goes to the viewer untouched.
    """

    def __init__(self, viewer: socket.socket, display: socket.socket) -> None:
        """Set up the queue between the reader and the sender thread."""
        self.viewer = viewer
        self.display = display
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
                    self.changed.notify_all()
        except OSError:
            pass
        finally:
            self.finish()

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
        """Deliver one pointer message from the viewer as paced steps."""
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
        session = Viewer(viewer, display)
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
    if STEP < 1 or STEP > 127 or GAP < 0:
        sys.exit("vnc_pointer_relay: SMOOTH_STEP must be 1 to 127 and SMOOTH_GAP 0 or more")
    listener = socket.socket()
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind(("127.0.0.1", LISTEN))
    listener.listen(8)
    accept_viewers(listener)


if __name__ == "__main__":
    main()
