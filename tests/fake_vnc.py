"""A pretend VNC display with a pretend guest behind it, for tests that need no QEMU.

The guest has a relative mouse, like the real one: each pointer message moves its arrow by the
difference to the message before it, and with limit=127 by at most that much per axis, which is
what was measured on a real Windows 95 guest. While the left button is held, movement draws a
black line on the white picture, the way a pencil in a paint program does; the right button draws
white. The arrow is part of the picture a client reads back (unless
show_arrow=False, for a guest whose pointer cannot be seen in the picture).

With sound=..., the display plays those bytes to a client that switches QEMU's audio messages on,
and then hangs up (or, with linger=True, stays connected and silent).
"""
from __future__ import annotations

import socket
import struct
import threading
from typing import Optional, Tuple

Point = Tuple[int, int]

# Rows of the arrow that are drawn, from its tip down: a black outline with white inside.
ARROW_ROWS = 10
BLACK = 0
WHITE = 255


class FakeDisplay:
    """Listens on a free loopback port and serves every client that connects."""

    def __init__(
        self,
        width: int = 320,
        height: int = 240,
        limit: Optional[int] = None,
        sound: Optional[bytes] = None,
        linger: bool = False,
        show_arrow: bool = True,
    ) -> None:
        """Start listening; self.port is the port to connect to."""
        self.width = width
        self.height = height
        self.limit = limit
        self.sound = sound
        self.linger = linger
        self.show_arrow = show_arrow
        self.closed = False
        # The picture without the arrow: one byte per pixel, 255 white or 0 black.
        self.canvas = bytearray([WHITE]) * (width * height)
        # Where the guest's arrow is. Shared by all clients, like the real guest's.
        self.arrow = (width // 2, height // 2)
        self.lock = threading.Lock()
        self.listener = socket.socket()
        self.listener.bind(("127.0.0.1", 0))
        self.listener.listen(8)
        self.port = self.listener.getsockname()[1]
        self.accepting = threading.Thread(target=self.accept, daemon=True)
        self.accepting.start()

    def accept(self) -> None:
        """Serve each client on a thread of its own until close() is called."""
        while True:
            try:
                client, _address = self.listener.accept()
            except OSError:
                return
            if self.closed:
                client.close()
                return
            threading.Thread(target=self.serve, args=(client,), daemon=True).start()

    def close(self) -> None:
        """Stop accepting clients and free the port.

        Closing a listening socket does not wake a thread that is waiting in accept(), and the
        port stays open until it wakes. So the waiting thread is woken with one last connection.
        """
        self.closed = True
        try:
            socket.create_connection(("127.0.0.1", self.port), 2).close()
        except OSError:
            pass
        self.accepting.join(2)
        self.listener.close()

    # ---- One client

    def serve(self, client: socket.socket) -> None:
        """Greet a client and answer its messages until it leaves."""

        def read(count: int) -> bytes:
            """Read exactly count bytes from the client."""
            data = bytearray()
            while len(data) < count:
                part = client.recv(count - len(data))
                if not part:
                    raise EOFError
                data += part
            return bytes(data)

        try:
            client.sendall(b"RFB 003.008\n")
            read(12)
            client.sendall(b"\x01\x01")  # one security type on offer: "None"
            read(1)
            client.sendall(bytes(4))  # accepted
            read(1)  # the "shared" flag
            name = b"pretend guest"
            client.sendall(
                struct.pack(">HH", self.width, self.height)
                + bytes(16)
                + struct.pack(">I", len(name))
                + name
            )
            # The position in this client's previous pointer message.
            previous = None
            while True:
                kind = read(1)[0]
                if kind == 0:  # pixel format: this display only ever sends one
                    read(19)
                elif kind == 2:  # encodings: likewise
                    read(4 * struct.unpack(">xH", read(3))[0])
                elif kind == 3:  # a request for the picture
                    read(9)
                    client.sendall(self.update())
                elif kind == 4:  # a key
                    read(7)
                elif kind == 5:  # the pointer
                    buttons, x, y = struct.unpack(">BHH", read(5))
                    self.move(previous, (x, y), buttons)
                    previous = (x, y)
                elif kind == 6:  # clipboard text
                    read(struct.unpack(">3xI", read(7))[0])
                elif kind == 255:  # QEMU's audio messages
                    read(1)
                    operation = struct.unpack(">H", read(2))[0]
                    if operation == 2:  # the sound format
                        read(6)
                    elif operation == 0 and self.sound is not None:  # "start sending"
                        self.play(client)
                        if not self.linger:
                            return
                else:
                    return
        except (EOFError, OSError):
            pass
        finally:
            client.close()

    def play(self, client: socket.socket) -> None:
        """Send the sound the way QEMU does: a start, the data in pieces, an end."""
        client.sendall(struct.pack(">BBH", 255, 1, 1))
        for at in range(0, len(self.sound), 4096):
            piece = self.sound[at:at + 4096]
            client.sendall(struct.pack(">BBHI", 255, 1, 2, len(piece)) + piece)
        client.sendall(struct.pack(">BBH", 255, 1, 0))

    # ---- The guest

    def move(self, previous: Optional[Point], position: Point, buttons: int) -> None:
        """Apply one pointer message: move the arrow, and draw if a button is held."""
        with self.lock:
            # A client's first message only tells the display where the client believes it is.
            change = (0, 0)
            if previous is not None:
                change = (position[0] - previous[0], position[1] - previous[1])
            if self.limit:
                change = tuple(max(-self.limit, min(self.limit, part)) for part in change)
            old = self.arrow
            new = (
                max(0, min(self.width - 1, old[0] + change[0])),
                max(0, min(self.height - 1, old[1] + change[1])),
            )
            if buttons & 1:
                self.line(old, new, BLACK)
            elif buttons & 4:
                self.line(old, new, WHITE)
            self.arrow = new

    def line(self, start: Point, end: Point, colour: int) -> None:
        """Draw a straight line of single pixels on the canvas, both ends included."""
        steps = max(abs(end[0] - start[0]), abs(end[1] - start[1]), 1)
        for i in range(steps + 1):
            # Rounded to the nearest pixel.
            x = start[0] + ((end[0] - start[0]) * 2 * i + steps) // (2 * steps)
            y = start[1] + ((end[1] - start[1]) * 2 * i + steps) // (2 * steps)
            self.canvas[y * self.width + x] = colour

    def update(self) -> bytes:
        """The whole picture, arrow included, as one raw 32-bit rectangle."""
        with self.lock:
            shown = bytearray(self.canvas)
            tip_x, tip_y = self.arrow
        for row in range(ARROW_ROWS if self.show_arrow else 0):
            y = tip_y + row
            if y >= self.height:
                break
            for column in range(row + 1):
                x = tip_x + column
                if x < self.width:
                    outline = column in (0, row)
                    shown[y * self.width + x] = BLACK if outline else WHITE
        pixels = bytearray(len(shown) * 4)
        for channel in range(3):
            pixels[channel::4] = shown
        header = struct.pack(">BxH", 0, 1) + struct.pack(">HHHHi", 0, 0, self.width, self.height, 0)
        return header + bytes(pixels)
