#!/usr/bin/env python3
"""Relay the sound of a QEMU guest to standard output as raw audio.

The output is signed 16-bit little-endian, stereo, 44100 Hz. The script connects to a VNC display
that QEMU offers on this machine's loopback address, asks only for the audio stream (QEMU's VNC
audio extension) and never requests the picture or sends keys or mouse events.

  qemu_vnc_audio.py [--port 5910] [--wait]          stream until the guest stops; with --wait,
                                                    keep trying until it is up, and again after
  qemu_vnc_audio.py [--port 5910] --stats SECONDS   listen for SECONDS and print what was heard
"""
from __future__ import annotations

import argparse
import os
import select
import socket
import struct
import sys
import time
from typing import Iterator, Optional, Tuple

SAMPLE_RATE = 44100
CHANNELS = 2
# QEMU's pseudo-encoding: a client that lists it is sent the audio messages.
ENCODING_AUDIO = -259
# The number QEMU's audio extension gives the sample format "signed 16-bit".
FORMAT_S16 = 3
# The server may not announce more than this many bytes of sound in one message.
DATA_MAX = 16 << 20

# Message types a VNC server sends (RFB protocol), and QEMU's own.
FRAMEBUFFER_UPDATE = 0
COLOUR_MAP = 1
BELL = 2
SERVER_CUT_TEXT = 3
QEMU_MESSAGE = 255
QEMU_AUDIO = 1
# What a QEMU audio message from the server announces.
AUDIO_END = 0
AUDIO_BEGIN = 1
AUDIO_DATA = 2


def tell(line: str) -> None:
    """Write one line to standard error."""
    sys.stderr.write(line + "\n")
    sys.stderr.flush()


def listener_gone() -> bool:
    """True when whoever was reading our output (a pipe or a remote shell) has gone away."""
    poller = select.poll()
    poller.register(1, select.POLLERR | select.POLLHUP)
    return bool(poller.poll(0))


def wait_for_data(sock: socket.socket, deadline: Optional[float]) -> None:
    """Wait until the server has sent something.

    Raises TimeoutError once the deadline (if any) has passed, and BrokenPipeError when nobody
    reads our output any more.
    """
    while not select.select([sock], [], [], 0.25 if deadline else 1.0)[0]:
        if deadline and time.time() >= deadline:
            raise TimeoutError
        if listener_gone():
            raise BrokenPipeError


def read_exactly(sock: socket.socket, count: int) -> bytes:
    """Read exactly count bytes from the server."""
    data = bytearray()
    while len(data) < count:
        part = sock.recv(count - len(data))
        if not part:
            raise EOFError
        data += part
    return bytes(data)


def skip(sock: socket.socket, count: int) -> None:
    """Read and throw away count bytes without holding them all in memory."""
    while count > 0:
        part = sock.recv(min(count, 65536))
        if not part:
            raise EOFError
        count -= len(part)


def connect(port: int) -> socket.socket:
    """Open the display, go through the VNC greeting and switch its audio messages on."""
    sock = socket.create_connection(("127.0.0.1", port), timeout=10)
    version = read_exactly(sock, 12)
    if not version.startswith(b"RFB 003."):
        raise RuntimeError("not a VNC server")
    sock.sendall(b"RFB 003.008\n")
    security_types = read_exactly(sock, read_exactly(sock, 1)[0])
    if 1 not in security_types:
        raise RuntimeError(
            "the display asks for a password; this relay only uses the open loopback display"
        )
    sock.sendall(b"\x01")  # security type "None"
    if struct.unpack(">I", read_exactly(sock, 4))[0] != 0:
        raise RuntimeError("the display refused the connection")
    sock.sendall(b"\x01")  # shared: do not disconnect anyone else
    read_exactly(sock, 20)  # width, height, pixel format
    skip(sock, struct.unpack(">I", read_exactly(sock, 4))[0])  # the desktop's name
    # The only encoding asked for is audio; then the sound format; then "start sending".
    sock.sendall(struct.pack(">BxHi", 2, 1, ENCODING_AUDIO))
    sock.sendall(
        struct.pack(">BBHBBI", QEMU_MESSAGE, QEMU_AUDIO, 2, FORMAT_S16, CHANNELS, SAMPLE_RATE)
    )
    sock.sendall(struct.pack(">BBH", QEMU_MESSAGE, QEMU_AUDIO, 0))
    sock.settimeout(None)
    return sock


def messages(sock: socket.socket, deadline: Optional[float] = None) -> Iterator[Tuple[str, bytes]]:
    """Yield ("begin" | "end" | "data", bytes) for each audio message from the server.

    Everything else the server may send is read and dropped.
    """
    while True:
        wait_for_data(sock, deadline)
        kind = read_exactly(sock, 1)[0]
        if kind == QEMU_MESSAGE:
            sub, what = struct.unpack(">BH", read_exactly(sock, 3))
            if sub != QEMU_AUDIO:
                raise RuntimeError("unexpected server message 255/%d" % sub)
            if what == AUDIO_DATA:
                length = struct.unpack(">I", read_exactly(sock, 4))[0]
                if length > DATA_MAX:
                    raise RuntimeError(
                        "the server announced %d bytes of sound in one message" % length
                    )
                yield "data", read_exactly(sock, length)
            else:
                yield ("begin" if what == AUDIO_BEGIN else "end"), b""
        elif kind == FRAMEBUFFER_UPDATE:
            # Only acknowledgements without picture data are expected: no picture was asked for.
            for _ in range(struct.unpack(">xH", read_exactly(sock, 3))[0]):
                encoding = struct.unpack(">4Hi", read_exactly(sock, 12))[4]
                if encoding >= 0:
                    raise RuntimeError("the server sent picture data that was not asked for")
        elif kind == BELL:
            pass
        elif kind == SERVER_CUT_TEXT:
            skip(sock, struct.unpack(">3xI", read_exactly(sock, 7))[0])
        elif kind == COLOUR_MAP:
            skip(sock, 6 * struct.unpack(">xHH", read_exactly(sock, 5))[1])
        else:
            raise RuntimeError("unexpected server message %d" % kind)


def stats(port: int, seconds: float) -> None:
    """Listen for a while and print how much sound arrived and how loud it was."""
    sock = connect(port)
    deadline = time.time() + seconds
    byte_count = 0
    begins = 0
    peak = 0
    crossings = 0
    previous = 0
    frames = 0
    stream_of_messages = messages(sock, deadline)
    while time.time() < deadline:
        try:
            kind, data = next(stream_of_messages)
        except TimeoutError:
            break
        if kind == "begin":
            begins += 1
        elif kind == "data":
            byte_count += len(data)
            # The left channel is enough for the level and for a rough pitch.
            for left, _right in struct.iter_unpack("<hh", data[:len(data) // 4 * 4]):
                if abs(left) > peak:
                    peak = abs(left)
                if (left >= 0) != (previous >= 0):
                    crossings += 1
                previous = left
                frames += 1
    seconds_heard = frames / SAMPLE_RATE
    if seconds_heard > 0.2 and peak > 200:
        tone = "%d Hz" % (crossings / 2 / seconds_heard)
    else:
        tone = "n/a"
    print(
        "audio starts seen: %d, sound data: %d bytes (%.2f s), peak level: %d of 32767, "
        "tone estimate: %s" % (begins, byte_count, seconds_heard, peak, tone)
    )


def quiet_exit() -> None:
    """Point standard output at nothing, so that the flush at exit cannot fail on a closed pipe."""
    try:
        os.dup2(os.open(os.devnull, os.O_WRONLY), 1)
    except OSError:
        pass


def stream(port: int, wait: bool) -> None:
    """Write the guest's sound to standard output until it ends or nobody reads it."""
    out = sys.stdout.buffer
    told = False
    while True:
        if listener_gone():
            return
        try:
            sock = connect(port)
        except (OSError, EOFError):
            if not wait:
                sys.exit("nothing is listening on 127.0.0.1:%d: is the guest running?" % port)
            if not told:
                tell("waiting for the guest to start")
                told = True
            time.sleep(2)
            continue
        told = False
        tell("connected: relaying sound")
        try:
            for kind, data in messages(sock):
                if kind == "data":
                    out.write(data)
                    out.flush()
        except BrokenPipeError:
            # Our listener left. This must come before ConnectionError, its parent class.
            quiet_exit()
            return
        except (EOFError, ConnectionError):
            tell("the display closed the connection")
        finally:
            sock.close()
        if not wait:
            return
        time.sleep(2)


def main() -> None:
    """Read the command line and run one of the two modes."""
    parser = argparse.ArgumentParser(
        description="Relay the sound of a QEMU guest to standard output as raw audio."
    )
    parser.add_argument("--port", type=int, default=5910, help="VNC port on 127.0.0.1")
    parser.add_argument("--wait", action="store_true", help="keep trying until the guest is up")
    parser.add_argument("--stats", type=float, metavar="SECONDS", help="listen, then report")
    args = parser.parse_args()
    try:
        if args.stats:
            stats(args.port, args.stats)
        else:
            stream(args.port, args.wait)
    except (BrokenPipeError, KeyboardInterrupt):
        quiet_exit()
    except (RuntimeError, OSError, EOFError) as error:
        sys.exit("qemu_vnc_audio: %s" % (error or "connection closed"))


if __name__ == "__main__":
    main()
