#!/usr/bin/env python3
"""Stand-in for qemu_vnc_audio.py in tests: FAKE_MODE=silent writes nothing (a guest that plays nothing);
FAKE_MODE=tone writes a quiet square wave at real-time speed."""
import os, struct, sys, time
if os.environ.get("FAKE_MODE") == "tone":
    block = b"".join(struct.pack("<hh", v, v) for v in ([800] * 50 + [-800] * 50)) * 10     # 1000 frames
    try:
        while True:
            sys.stdout.buffer.write(block); sys.stdout.buffer.flush(); time.sleep(1000 / 44100)
    except BrokenPipeError:
        os.dup2(os.open(os.devnull, os.O_WRONLY), 1)
else:
    while True: time.sleep(3600)
