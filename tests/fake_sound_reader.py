#!/usr/bin/env python3
"""A stand-in for qemu_vnc_audio.py in the tests of the sound page.

FAKE_MODE=tone writes a quiet square wave at the speed real sound arrives. Anything else writes
nothing at all, like a guest that plays nothing.
"""
import os
import struct
import sys
import time

FRAMES_PER_BLOCK = 1000
SAMPLE_RATE = 44100


def tone() -> None:
    """Write blocks of a square wave for ever, one block per block's worth of time."""
    half_wave = [800] * 50 + [-800] * 50
    block = b"".join(struct.pack("<hh", value, value) for value in half_wave) * 10
    try:
        while True:
            sys.stdout.buffer.write(block)
            sys.stdout.buffer.flush()
            time.sleep(FRAMES_PER_BLOCK / SAMPLE_RATE)
    except BrokenPipeError:
        # The reader has gone: point standard output at nothing so that exiting cannot fail.
        os.dup2(os.open(os.devnull, os.O_WRONLY), 1)


def silence() -> None:
    """Write nothing, for ever."""
    while True:
        time.sleep(3600)


if __name__ == "__main__":
    if os.environ.get("FAKE_MODE") == "tone":
        tone()
    else:
        silence()
