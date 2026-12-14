#!/usr/bin/env python3
"""Measure where a guest's pointer really lands when a VNC client moves it.

Connects to a VNC display without a password (QEMU's own, or vnc_pointer_relay.py in front of it),
sends a fixed list of pointer moves and reads the picture back over the same connection to find
the guest's arrow. Prints one line per move and a summary. By default it sends pointer moves only:
no button and no key is ever pressed.

  measure_pointer.py --port 5911                          one VNC event per move, straight to
                                                          QEMU (the baseline)
  measure_pointer.py --port 5910                          the same moves through the relay
  measure_pointer.py --port 5911 --step 110 --gap 0.035   split each move here, to try other
                                                          steps and gaps
  measure_pointer.py --port 5910 --mode tap  --area 90,70,590,330    taps (this presses the
                                                                     button: see below)
  measure_pointer.py --port 5910 --mode drag --area 90,70,590,330    drags, left button held
  measure_pointer.py --port 5910 --mode quick --area 90,70,590,330 --count 100    many taps
                                                                     one after the other

How a move is measured: the guest pointer is first pushed into the top left corner in slow small
steps and walked to the start point. Its real place A is read from the picture. Then the move to
the target is sent, and the landing place L is read once it has stopped changing. The error is
L - (A + target - start), per axis, in pixels.

Taps and drags (--mode tap, --mode drag) press the left button, so they need somewhere harmless
that shows where the button went down: a paint program in the guest, with a tool that draws thin
black marks on white (a pencil), its window in front, and --area set to a rectangle of the screen
that lies well inside its white canvas. Every press happens inside that rectangle. A tap is sent
the way a touch viewer sends it: one event with the button down at the target, far from where the
pointer was, and one with it up. A drag is a press at the start, one event at the target with the
button held, and a release. The mark is read from the picture: a dot for a tap, a line for a drag,
and its position is compared with where the press and the release were asked for. Before each one
the right button is clicked once in the middle of the area (it draws white on white) so that a
button the guest still believes held is let go. Clear the canvas between runs.

Quick taps (--mode quick) are for a setup where taps already land in the right place, to see how
reliably they arrive: many taps one after the other, --hold seconds with the button down and
--every seconds to the next, each on its own point of a grid and far from the tap before. No walk
into the corner in between, so a hundred take under a minute. Afterwards every point either has
its dot or has not, and any other new black pixel is counted. They need the same paint program,
with a tool that draws one pixel for a tap, and a canvas cleared before the run.

With the relay in tablet mode (SMOOTH_TABLET) the same measurements apply. If the moves then land
off target by an amount that grows evenly across the screen, the guest's tablet driver spreads a
different part of the tablet over the screen than the relay assumes. Give the relay's current
setting with --tablet-area and the summary ends with the SMOOTH_TABLET_AREA that fits this guest:

  measure_pointer.py --port 5910 --tablet-area 167.9,166.1,4872.9,3613.0

Needs: a guest that draws the standard arrow pointer (black outline, white inside) into the
picture, guest pointer acceleration off, and nothing else moving the pointer meanwhile. A move
whose start or landing cannot be read with certainty (no arrow found, or more than one thing that
looks like it) is reported as unread and left out of the summary.
"""
from __future__ import annotations

import argparse
import socket
import struct
import sys
import time
from typing import List, Optional, Sequence, Tuple

Point = Tuple[int, int]
Area = Tuple[int, int, int, int]
# A stretch of one axis of a tablet, and a part of its surface (left, top, right, bottom), in the
# tablet's own units.
Span = Tuple[float, float]
TabletArea = Tuple[float, float, float, float]

# The slow, safe way of getting the guest pointer to a start point: pixels per step, and seconds
# between steps.
WALK_STEP = 40
WALK_GAP = 0.08
# Rows of the arrow pointer that must match, counted from its tip.
ARROW_ROWS = 10
# Seconds a button is held before the next event.
HOLD = 0.1
# A tap's mark may be this many pixels across and still count as a dot.
DOT = 2
# Quick taps: the distance between the points of their grid, how far a tap is from the one
# before it at least, and how long to wait at most for the picture to stop changing afterwards.
GRID = 20
FAR = 100
SETTLE = 60.0
# No pointer picture is wider or higher than this many pixels.
POINTER_SIZE = 32
# For each value a colour channel can have: 1 if it counts as black, or as white.
IS_DARK = bytes(1 if value < 40 else 0 for value in range(256))
IS_LIGHT = bytes(1 if value > 215 else 0 for value in range(256))

LEFT_BUTTON = 1
RIGHT_BUTTON = 4


def pause(seconds: float) -> None:
    """Wait. A function of its own so that the tests can shorten the waits."""
    time.sleep(seconds)


def apart(a: Point, b: Point) -> int:
    """How far apart two points are: the larger of the two axis distances, in pixels."""
    return max(abs(a[0] - b[0]), abs(a[1] - b[1]))


def tab_line(*fields: object) -> str:
    """One line of the results: the fields separated by tabs."""
    return "\t".join(str(field) for field in fields)


class Vnc:
    """A VNC client that can move the pointer and read the whole picture back."""

    def __init__(self, port: int) -> None:
        """Connect to a display on the loopback address and ask for plain 32-bit pixels."""
        self.sock = socket.create_connection(("127.0.0.1", port), 10)
        self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        if not self.read(12).startswith(b"RFB 003."):
            sys.exit("not a VNC server")
        self.sock.sendall(b"RFB 003.008\n")
        security_types = self.read(self.read(1)[0])
        if 1 not in security_types:
            sys.exit("the display asks for a password; this tool needs one without")
        self.sock.sendall(b"\x01")  # security type "None"
        if struct.unpack(">I", self.read(4))[0]:
            sys.exit("the server refused the connection")
        self.sock.sendall(b"\x01")  # shared: do not disconnect anyone else
        self.width, self.height = struct.unpack(">HH", self.read(4))
        self.read(16)  # the server's pixel format, replaced below
        self.read(struct.unpack(">I", self.read(4))[0])  # the desktop's name
        # 32 bits per pixel, little-endian, so the bytes of a pixel are blue, green, red, unused.
        self.sock.sendall(
            struct.pack(">BxxxBBBBHHHBBBxxx", 0, 32, 24, 0, 1, 255, 255, 255, 16, 8, 0)
        )
        # The raw encoding only.
        self.sock.sendall(struct.pack(">BxHi", 2, 1, 0))
        self.picture = bytearray(self.width * self.height * 4)

    def close(self) -> None:
        """Close the connection."""
        self.sock.close()

    def read(self, count: int) -> bytes:
        """Read exactly count bytes from the server."""
        data = bytearray()
        while len(data) < count:
            part = self.sock.recv(min(count - len(data), 1 << 20))
            if not part:
                sys.exit("the server closed the connection")
            data += part
        return bytes(data)

    def pointer(self, x: int, y: int, buttons: int = 0) -> None:
        """Send one pointer event."""
        self.sock.sendall(struct.pack(">BBHH", 5, buttons, x, y))

    def glide(self, start: Point, end: Point, step: int, gap: float, buttons: int = 0) -> None:
        """Send the move from start to end in steps of at most step pixels, gap seconds apart.

        With step 0 the whole move is one event.
        """
        longest = max(apart(start, end), 1)
        steps = 1 if step <= 0 else -(-longest // step)  # divided, rounded up
        for i in range(1, steps + 1):
            x = start[0] + (end[0] - start[0]) * i // steps
            y = start[1] + (end[1] - start[1]) * i // steps
            self.pointer(x, y, buttons)
            if i < steps or step > 0:
                pause(gap)

    def home(self, believed: Point) -> None:
        """Push the guest pointer into the top left corner, slowly.

        believed is where this side thinks the pointer is. Walking to the far corner and then a
        whole screen back ends in the top left corner wherever the guest pointer really was.
        """
        far_corner = (self.width - 1, self.height - 1)
        self.glide(believed, far_corner, WALK_STEP, WALK_GAP)
        self.glide(far_corner, (0, 0), WALK_STEP, WALK_GAP)

    def frame(self) -> None:
        """Ask for the whole picture and wait for it."""
        self.sock.sendall(struct.pack(">BBHHHH", 3, 0, 0, 0, self.width, self.height))
        while True:
            kind = self.read(1)[0]
            if kind == 0:
                self.read_update()
                return
            if kind == 1:  # a colour map: read and dropped
                self.read(6 * struct.unpack(">xHH", self.read(5))[1])
            elif kind == 2:  # a bell
                pass
            elif kind == 3:  # clipboard text: read and dropped
                self.read(struct.unpack(">3xI", self.read(7))[0])
            else:
                sys.exit("unexpected message %d from the server" % kind)

    def read_update(self) -> None:
        """Read the rectangles of one picture update into self.picture."""
        for _ in range(struct.unpack(">xH", self.read(3))[0]):
            x, y, width, height, encoding = struct.unpack(">HHHHi", self.read(12))
            if encoding != 0:
                sys.exit("the server sent an encoding that was not asked for (%d)" % encoding)
            data = self.read(width * height * 4)
            for row in range(height):
                at = ((y + row) * self.width + x) * 4
                self.picture[at:at + width * 4] = data[row * width * 4:(row + 1) * width * 4]

    def pixels_where(self, table: bytes) -> int:
        """The picture as one big number, a byte per pixel: 1 where all three colours pass."""
        result = -1  # as a binary number: every bit set
        for channel in range(3):
            passed = int.from_bytes(bytes(self.picture[channel::4]).translate(table), "big")
            result &= passed
        return result

    def dark(self) -> int:
        """A fresh picture as one big number, a byte per pixel: 1 where the pixel is black."""
        self.frame()
        return self.pixels_where(IS_DARK)

    def marks(self, before: int, after: int, area: Area) -> List[Point]:
        """The pixels inside area that are black in after and were not in before."""
        new = (after & ~before).to_bytes(self.width * self.height, "big")
        left, top, right, bottom = area
        found = []
        for y in range(top, bottom + 1):
            row = new[y * self.width + left:y * self.width + right + 1]
            at = row.find(b"\1")
            while at >= 0:
                found.append((left + at, y))
                at = row.find(b"\1", at + 1)
        return found

    def arrow(self) -> Optional[Point]:
        """The tip of the guest's arrow in a fresh picture, or None unless exactly one is found."""
        self.frame()
        black = self.pixels_where(IS_DARK)
        white = self.pixels_where(IS_LIGHT)
        # One byte per pixel: 1 black, 2 white, 0 anything else.
        kinds = (black + 2 * white).to_bytes(self.width * self.height, "big")
        # The arrow's rows from its tip down: a black outline with white inside.
        rows = [b"\1"] + [b"\1" + b"\2" * (row - 1) + b"\1" for row in range(1, ARROW_ROWS)]
        last = rows[-1]
        found = []
        at = kinds.find(last)
        while at >= 0:
            x = at % self.width
            y = at // self.width - (ARROW_ROWS - 1)
            on_screen = y >= 0 and x + len(last) <= self.width
            if on_screen and all(
                kinds.startswith(rows[row], (y + row) * self.width + x)
                for row in range(ARROW_ROWS)
            ):
                found.append((x, y))
            at = kinds.find(last, at + 1)
        return found[0] if len(found) == 1 else None

    def settled(self, limit: float = 4.0) -> Optional[Point]:
        """The arrow's place once two readings in a row agree, or None after limit seconds."""
        end = time.monotonic() + limit
        previous = None
        while time.monotonic() < end:
            pause(0.25)
            place = self.arrow()
            if place is not None and place == previous:
                return place
            previous = place
        return None


def line_through(points: Sequence[Tuple[float, float]]) -> Optional[Tuple[float, float, float]]:
    """The straight line y = slope * x + offset that lies closest to the points (least squares).

    Returns the slope, the offset and how far the worst point is from the line along y. None
    with fewer than three points, or when they do not spread along x.
    """
    count = len(points)
    if count < 3:
        return None
    mean_x = sum(x for x, _ in points) / count
    mean_y = sum(y for _, y in points) / count
    spread = sum((x - mean_x) ** 2 for x, _ in points)
    if spread == 0:
        return None
    slope = sum((x - mean_x) * (y - mean_y) for x, y in points) / spread
    offset = mean_y - slope * mean_x
    worst = max(abs(y - (slope * x + offset)) for x, y in points)
    return (slope, offset, worst)


def fitting_span(low: float, high: float, pixels: int, slope: float, offset: float) -> Span:
    """The stretch of one tablet axis that the guest's driver spreads over the screen.

    low and high are what the relay assumed during the run, pixels is the size of the screen
    along that axis, and landed = slope * target + offset is what was measured with it. The relay
    aims at the middle of a pixel, and a driver that cuts a place down to a whole pixel lands
    half a pixel lower on average: that is where the halves come from.
    """
    assumed = high - low
    fits_low = low - (offset + 0.5 * (1 - slope)) * assumed / (slope * pixels)
    return (fits_low, fits_low + assumed / slope)


def report_tablet_area(
    assumed: TabletArea, width: int, height: int, landings: Sequence[Tuple[Point, Point]]
) -> None:
    """Print the measured moves as two straight lines, and the tablet area that fits them."""
    across = line_through([(target[0], landed[0]) for target, landed in landings])
    down = line_through([(target[1], landed[1]) for target, landed in landings])
    if not across or not down or across[0] <= 0 or down[0] <= 0:
        print("# tablet area: too few moves were read to work it out")
        return
    print(
        "# as straight lines: landed x = %.4f * target x %+.2f, landed y = %.4f * target y %+.2f. "
        "Worst reading off those lines: %.1f pixels (more than 2: the area below cannot be "
        "trusted)." % (across[0], across[1], down[0], down[1], max(across[2], down[2]))
    )
    left, right = fitting_span(assumed[0], assumed[2], width, across[0], across[1])
    top, bottom = fitting_span(assumed[1], assumed[3], height, down[0], down[1])
    print(
        "# this guest's driver spreads this part of the tablet over the screen: "
        "SMOOTH_TABLET_AREA=%.1f,%.1f,%.1f,%.1f" % (left, top, right, bottom)
    )


def moves(
    width: int, height: int, count: int, area: Optional[Area] = None
) -> List[Tuple[Point, Point]]:
    """A fixed list of (start, target) pairs.

    The same on every run, spread over the screen (or over area), small and large moves mixed.
    """
    if area:
        left, top, right, bottom = area
        # Points on a pretend screen of the area's size come out 20 pixels in from its top left.
        return [
            ((left - 20 + s[0], top - 20 + s[1]), (left - 20 + t[0], top - 20 + t[1]))
            for s, t in moves(right - left + 50, bottom - top + 60, count)
        ]
    state = 20261213

    def between(low: int, high: int) -> int:
        """The next number of a fixed pseudo-random sequence, from low to high."""
        nonlocal state
        state = (1103515245 * state + 12345) % (1 << 31)
        return low + (state >> 8) % (high - low + 1)

    pairs: List[Tuple[Point, Point]] = []
    while len(pairs) < count:
        # Away from the edges, so that the whole arrow stays in the picture.
        start = (between(20, width - 30), between(20, height - 40))
        target = (between(20, width - 30), between(20, height - 40))
        if start != target:
            pairs.append((start, target))
    return pairs


def measure_moves(vnc: Vnc, args: argparse.Namespace) -> None:
    """Plain moves: read the arrow before and after each one."""
    print(
        tab_line(
            "label", "move", "start_x", "start_y", "target_x", "target_y", "distance",
            "found_start_x", "found_start_y", "landed_x", "landed_y", "error_x", "error_y",
        )
    )
    errors = []  # (size of the error, length of the move) for each move that could be read
    landings: List[Tuple[Point, Point]] = []  # (target, where it landed) for the same moves
    unread = 0
    far_corner = (vnc.width - 1, vnc.height - 1)
    for number, (start, target) in enumerate(moves(vnc.width, vnc.height, args.count), 1):
        # Jump towards the far corner (however much of that arrives), then walk a whole screen
        # back: that ends in the top left corner wherever the guest pointer was.
        vnc.pointer(*far_corner)
        pause(WALK_GAP)
        vnc.glide(far_corner, (0, 0), WALK_STEP, WALK_GAP)
        vnc.glide((0, 0), start, WALK_STEP, WALK_GAP)
        found_start = vnc.settled()
        vnc.glide(start, target, args.step, args.gap)
        landed = vnc.settled() if found_start else None
        length = apart(start, target)
        asked = (args.label, number, start[0], start[1], target[0], target[1], length)
        if not found_start or not landed:
            unread += 1
            seen = found_start if found_start else ("unread", "unread")
            print(tab_line(*asked, seen[0], seen[1], "unread", "unread", "", ""))
        else:
            error_x = landed[0] - (found_start[0] + target[0] - start[0])
            error_y = landed[1] - (found_start[1] + target[1] - start[1])
            errors.append((max(abs(error_x), abs(error_y)), length))
            landings.append((target, landed))
            print(tab_line(*asked, *found_start, *landed, error_x, error_y))
        sys.stdout.flush()
    if not errors:
        print(
            "# no move could be read (%d unread): is the standard arrow pointer visible in the "
            "picture?" % unread
        )
        return
    sizes = sorted(size for size, _ in errors)
    short = [size for size, length in errors if length <= 127]
    long = [size for size, length in errors if length > 127]
    print(
        "# read %d of %d moves (%d unread). On target (error 0): %d. Within 2 pixels: %d. "
        "Median error %d, largest %d pixels."
        % (
            len(sizes), args.count, unread, sizes.count(0),
            sum(1 for size in sizes if size <= 2), sizes[len(sizes) // 2], sizes[-1],
        )
    )
    print(
        "# moves of at most 127 pixels: %d on target of %d. Longer moves: %d on target of %d."
        % (short.count(0), len(short), long.count(0), len(long))
    )
    if args.tablet_area:
        report_tablet_area(args.tablet_area, vnc.width, vnc.height, landings)


def release_buttons(vnc: Vnc, believed: Point, middle: Point) -> None:
    """Click the right button once in the middle of the area.

    In a paint program that draws white on white, and it makes the guest let go of a left button
    it may still believe held.
    """
    vnc.glide(believed, middle, WALK_STEP, WALK_GAP)
    vnc.pointer(middle[0], middle[1], RIGHT_BUTTON)
    pause(HOLD)
    vnc.pointer(middle[0], middle[1], 0)
    pause(HOLD)


def send_tap(vnc: Vnc, start: Point, target: Point, step: int, gap: float) -> None:
    """A tap at target, with the pointer at start: button down there, then up."""
    if step > 0:
        vnc.glide(start, target, step, gap)
    vnc.pointer(target[0], target[1], LEFT_BUTTON)
    pause(HOLD)
    vnc.pointer(target[0], target[1], 0)


def send_drag(vnc: Vnc, start: Point, target: Point, step: int, gap: float) -> None:
    """A drag: button down at start, the move to target with it held, button up."""
    vnc.pointer(start[0], start[1], LEFT_BUTTON)
    pause(HOLD)
    vnc.glide(start, target, step, gap, LEFT_BUTTON)
    pause(HOLD if step <= 0 else 0)
    vnc.pointer(target[0], target[1], 0)


def measure_buttons(vnc: Vnc, args: argparse.Namespace) -> None:
    """Taps or drags inside args.area, read back from the marks they leave in a paint program."""
    area = args.area
    middle = ((area[0] + area[2]) // 2, (area[1] + area[3]) // 2)
    print(
        tab_line(
            "label", "mode", "number", "start_x", "start_y", "target_x", "target_y", "distance",
            "mark_pixels", "press_x", "press_y", "release_x", "release_y",
            "press_error", "release_error",
        )
    )
    results = []  # per mark: (error at the press, error at the release or width of a tap's mark)
    no_mark = 0
    far_corner = (vnc.width - 1, vnc.height - 1)
    vnc.pointer(*far_corner)
    pause(WALK_GAP)
    vnc.glide(far_corner, (0, 0), WALK_STEP, WALK_GAP)
    believed = (0, 0)
    for number, (start, target) in enumerate(
        moves(vnc.width, vnc.height, args.count, area), 1
    ):
        release_buttons(vnc, believed, middle)
        vnc.home(middle)
        pause(0.3)
        before = vnc.dark()
        vnc.glide((0, 0), start, WALK_STEP, WALK_GAP)
        pause(0.2)
        if args.mode == "tap":
            send_tap(vnc, start, target, args.step, args.gap)
        else:
            send_drag(vnc, start, target, args.step, args.gap)
        pause(1.0)  # time for a relay in between to finish delivering
        vnc.home(target)
        believed = (0, 0)
        pause(0.4)
        marks = vnc.marks(before, vnc.dark(), area)
        asked = (
            args.label, args.mode, number, start[0], start[1], target[0], target[1],
            apart(start, target), len(marks),
        )
        if not marks:
            no_mark += 1
            print(tab_line(*asked, "none", "none", "none", "none", "", ""))
        elif args.mode == "tap":
            press = min(marks, key=lambda mark: apart(mark, target))
            across = max(apart(mark, press) for mark in marks)
            smeared = 0 if across <= DOT else across
            results.append((apart(press, target), smeared))
            remark = "mark is %d wide" % across if smeared else ""
            print(tab_line(*asked, press[0], press[1], "", "", apart(press, target), remark))
        else:
            press = min(marks, key=lambda mark: apart(mark, start))
            release = min(marks, key=lambda mark: apart(mark, target))
            results.append((apart(press, start), apart(release, target)))
            print(
                tab_line(*asked, *press, *release, apart(press, start), apart(release, target))
            )
        sys.stdout.flush()
    release_buttons(vnc, believed, middle)
    vnc.home(middle)
    if args.mode == "tap":
        print(
            "# taps: %d of %d left a dot within 1 pixel of the target. No mark at all: %d. "
            "Smeared into a line: %d. Largest error %d pixels."
            % (
                sum(1 for error, smeared in results if error <= 1 and not smeared),
                args.count, no_mark,
                sum(1 for _, smeared in results if smeared),
                max([error for error, _ in results] or [0]),
            )
        )
    else:
        print(
            "# drags: %d of %d began and ended within 1 pixel of where asked. No mark at all: "
            "%d. Largest error at the press %d, at the release %d pixels."
            % (
                sum(1 for press, release in results if press <= 1 and release <= 1),
                args.count, no_mark,
                max([press for press, _ in results] or [0]),
                max([release for _, release in results] or [0]),
            )
        )


def quick_places(area: Area, count: int, parked: Optional[Point] = None) -> List[Point]:
    """Where the quick taps go: points of a grid inside area, none twice, each far from the last.

    The same list every time, from a small pseudo-random generator with a fixed start. No tap
    goes where the pointer is parked while the picture is read (parked): the pointer's own
    picture would cover the dot, and the tap would count as lost.
    """
    left, top, right, bottom = area
    grid = [
        (x, y)
        for y in range(top + GRID // 2, bottom - GRID // 4, GRID)
        for x in range(left + GRID // 2, right - GRID // 4, GRID)
        if parked is None or max(abs(x - parked[0]), abs(y - parked[1])) >= POINTER_SIZE
    ]
    state = 20261213
    places: List[Point] = []
    # Tries enough for half the grid's points; an area with fewer, or too small for taps that
    # far apart, runs out of them.
    for _ in range(200 * count):
        state = (1103515245 * state + 12345) % (1 << 31)
        place = grid[(state >> 8) % len(grid)] if grid else (left, top)
        if place not in places and (not places or apart(place, places[-1]) > FAR):
            places.append(place)
        if len(places) == count:
            return places
    sys.exit(
        "--mode quick: %d taps, each on its own grid point and more than %d pixels from the one "
        "before, do not fit into this area (it has room for about %d)"
        % (count, FAR, len(places))
    )


def settled_picture(vnc: Vnc) -> int:
    """The black pixels of the picture once it has stopped changing.

    A relay in between may still be delivering taps when the last one has been sent.
    """
    pause(1.0)
    picture = vnc.dark()
    give_up = time.monotonic() + SETTLE
    while time.monotonic() < give_up:
        pause(0.7)
        again = vnc.dark()
        if again == picture:
            break
        picture = again
    return picture


def measure_quick_taps(vnc: Vnc, args: argparse.Namespace) -> None:
    """Many taps one after the other inside args.area, then a count of the dots they left."""
    # Somewhere out of the way while the picture is read: near the bottom right corner.
    park = (vnc.width - 20, vnc.height - 40)
    places = quick_places(args.area, args.count, park)
    print(tab_line("label", "mode", "number", "x", "y", "dot"))
    vnc.pointer(*park)
    pause(0.8)
    before = vnc.dark()
    for x, y in places:
        vnc.pointer(x, y, LEFT_BUTTON)
        pause(args.hold)
        vnc.pointer(x, y, 0)
        pause(args.every)
    vnc.pointer(*park)
    marks = set(vnc.marks(before, settled_picture(vnc), args.area))
    for number, place in enumerate(places, 1):
        dot = "yes" if place in marks else "no"
        print(tab_line(args.label, args.mode, number, place[0], place[1], dot))
    print(
        "# quick taps, held %g s, %g s apart: %d of %d left a dot on the pixel asked for. "
        "No dot there: %d. New black pixels anywhere else in the area: %d."
        % (
            args.hold, args.every, sum(1 for place in places if place in marks), len(places),
            sum(1 for place in places if place not in marks), len(marks - set(places)),
        )
    )


def parse_area(text: Optional[str], width: int, height: int) -> Optional[Area]:
    """Read "x1,y1,x2,y2"; None unless it is a rectangle on the screen of a useful size."""
    try:
        left, top, right, bottom = (int(number) for number in (text or "").split(","))
    except ValueError:
        return None
    if 0 <= left and left + 80 < right < width and 0 <= top and top + 80 < bottom < height:
        return (left, top, right, bottom)
    return None


def parse_tablet_area(text: str) -> TabletArea:
    """Read "left,top,right,bottom" in tablet units, as the relay's SMOOTH_TABLET_AREA has it."""
    try:
        left, top, right, bottom = (float(number) for number in text.split(","))
    except ValueError:
        raise argparse.ArgumentTypeError("four numbers are needed: left,top,right,bottom")
    if right <= left or bottom <= top:
        raise argparse.ArgumentTypeError("right and bottom must be the larger numbers")
    return (left, top, right, bottom)


def main(arguments: Optional[Sequence[str]] = None) -> None:
    """Read the command line, connect and run the measurement that was asked for."""
    parser = argparse.ArgumentParser(
        description="Measure where a guest's pointer lands when a VNC client moves it."
    )
    parser.add_argument(
        "--port", type=int, required=True,
        help="VNC port on 127.0.0.1 (QEMU's display, or the relay)",
    )
    parser.add_argument(
        "--step", type=int, default=0,
        help="split each move into steps of at most this many pixels (0: one event)",
    )
    parser.add_argument("--gap", type=float, default=0.035, help="seconds between those steps")
    parser.add_argument("--count", type=int, default=30, help="number of moves")
    parser.add_argument("--label", default="", help="text for the first column")
    parser.add_argument(
        "--mode", choices=("move", "tap", "drag", "quick"), default="move",
        help="tap, drag and quick press the left button: read the notes first",
    )
    parser.add_argument(
        "--area",
        help="x1,y1,x2,y2: for tap, drag and quick, a rectangle well inside the white canvas "
        "of a paint program",
    )
    parser.add_argument(
        "--hold", type=float, default=HOLD,
        help="for quick: seconds the button is held down in each tap",
    )
    parser.add_argument(
        "--every", type=float, default=0.3,
        help="for quick: seconds from one tap's release to the next tap",
    )
    parser.add_argument(
        "--tablet-area", type=parse_tablet_area,
        help="for plain moves through the relay in tablet mode: the relay's SMOOTH_TABLET_AREA "
        "during this run; the summary then gives the area that fits this guest's tablet driver",
    )
    args = parser.parse_args(arguments)
    vnc = Vnc(args.port)
    try:
        print(
            "# screen %dx%d, port %d, mode %s, step %d, gap %g, %d moves"
            % (vnc.width, vnc.height, args.port, args.mode, args.step, args.gap, args.count)
        )
        if args.mode == "move":
            measure_moves(vnc, args)
            return
        args.area = parse_area(args.area, vnc.width, vnc.height)
        if not args.area:
            sys.exit(
                "--mode %s needs --area x1,y1,x2,y2 inside the canvas of a paint program in the "
                "guest" % args.mode
            )
        if args.mode == "quick":
            measure_quick_taps(vnc, args)
        else:
            measure_buttons(vnc, args)
    finally:
        vnc.close()


if __name__ == "__main__":
    main()
