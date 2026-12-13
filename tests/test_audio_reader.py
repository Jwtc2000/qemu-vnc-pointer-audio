"""Tests for qemu_vnc_audio.py against a pretend display that plays a known sound (fake_vnc.py).

    python3 -m unittest discover -s tests -v
"""
from __future__ import annotations

import os
import re
import socket
import struct
import subprocess
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from fake_vnc import FakeDisplay  # noqa: E402

READER = os.path.join(HERE, "..", "qemu_vnc_audio.py")
# Half a second of a 441 Hz square wave: 100 frames to a wave, 16-bit stereo.
WAVE = [8000] * 50 + [-8000] * 50
SOUND = b"".join(struct.pack("<hh", value, value) for value in WAVE) * 220


def read_sound(*options: str) -> subprocess.CompletedProcess:
    """Run the reader with these options and wait for it to end."""
    return subprocess.run(
        [sys.executable, READER] + list(options),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=30,
    )


class Reader(unittest.TestCase):
    """What the reader writes for what the display sends."""

    def test_the_sound_comes_out_unchanged(self):
        display = FakeDisplay(sound=SOUND)
        result = read_sound("--port", str(display.port))
        display.close()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, SOUND)
        self.assertIn(b"connected", result.stderr)

    def test_stats_report_what_was_heard(self):
        display = FakeDisplay(sound=SOUND, linger=True)
        result = read_sound("--port", str(display.port), "--stats", "1")
        display.close()
        report = result.stdout.decode()
        self.assertIn("audio starts seen: 1,", report)
        self.assertIn("sound data: %d bytes (0.50 s)" % len(SOUND), report)
        self.assertIn("peak level: 8000 of 32767", report)
        self.assertTrue(re.search(r"tone estimate: 4[34]\d Hz", report), report)

    def test_nothing_listening_is_an_error_without_wait(self):
        # A port that was free a moment ago.
        probe = socket.socket()
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
        probe.close()
        result = read_sound("--port", str(port))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"nothing is listening", result.stderr)


if __name__ == "__main__":
    unittest.main()
