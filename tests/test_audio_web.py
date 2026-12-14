"""Tests for audio_web.py: its pacing logic alone, and the web server with a stand-in sound source.

    python3 -m unittest discover -s tests -v
"""
from __future__ import annotations

import http.client
import os
import shutil
import socket
import subprocess
import sys
import time
import unittest
from typing import Dict, List, Optional, Tuple

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
import audio_web  # noqa: E402

RATE = audio_web.RATE
CHUNK = 4096
# One chunk of loud sound (peak 16384) and one of background level (peak 16).
LOUD = (b"\x00\x40" * 2) * (CHUNK // 4)
SOFT = (b"\x10\x00" * 2) * (CHUNK // 4)


def play(pacer: audio_web.Pacer, chunk: bytes, seconds: float, now: float) -> Tuple[int, float]:
    """Feed sound at the speed it plays for a while; return (bytes that came out, the time)."""
    out = 0
    for _ in range(int(seconds * RATE / CHUNK)):
        now += CHUNK / RATE
        out += len(pacer.feed(chunk, now))
    return out, now


def chunks_in(seconds: float) -> int:
    """The bytes of sound that whole chunks make in that many seconds."""
    return int(seconds * RATE / CHUNK) * CHUNK


class PacerTests(unittest.TestCase):
    """When the Pacer pays lost time back with silence, and when it does not."""

    def setUp(self):
        self.fills: List[str] = []
        self.pacer = audio_web.Pacer(self.fills.append)

    def test_steady_sound_passes_through_unchanged(self):
        out, _ = play(self.pacer, LOUD, 5, 100.0)
        out += len(self.pacer.flush())
        self.assertEqual(out, chunks_in(5))
        self.assertEqual(self.fills, [])

    def test_short_stall_inside_loud_sound_is_not_filled(self):
        _, now = play(self.pacer, LOUD, 2, 0.0)
        # The guest stops for 0.8 s, then carries on, still loud.
        now += 0.8
        play(self.pacer, LOUD, 3, now)
        self.assertEqual(self.fills, [])

    def test_stall_is_paid_back_once_the_sound_is_quiet(self):
        _, now = play(self.pacer, LOUD, 2, 0.0)
        now += 0.8
        _, now = play(self.pacer, LOUD, 1, now)
        before = self.pacer.sent
        play(self.pacer, SOFT, 1, now)
        self.assertEqual(len(self.fills), 1)
        # What went out beyond the second of quiet sound itself. One chunk is always held back.
        extra = self.pacer.sent - before - chunks_in(1) + CHUNK
        self.assertGreater(extra, 0.6 * RATE)
        self.assertLess(extra, 0.9 * RATE)

    def test_fill_is_capped_and_forced_when_two_seconds_are_missing(self):
        _, now = play(self.pacer, LOUD, 1, 0.0)
        now += 3.0
        before = self.pacer.sent
        self.pacer.feed(LOUD, now + CHUNK / RATE)
        self.assertEqual(len(self.fills), 1)
        # At most one second of silence at a time.
        self.assertLessEqual(self.pacer.sent - before, RATE * 1.0 + 2 * CHUNK)

    def test_long_silence_is_not_filled_at_all(self):
        _, now = play(self.pacer, LOUD, 1, 0.0)
        # The guest plays nothing for an hour.
        now += 3600.0
        before = self.pacer.sent
        play(self.pacer, SOFT, 2, now)
        self.assertEqual(self.fills, [])
        self.assertLess(self.pacer.sent - before, 2 * RATE + 2 * CHUNK)

    def test_flush_hands_out_the_last_chunk(self):
        self.assertEqual(self.pacer.feed(LOUD, 1.0), b"")
        self.assertEqual(self.pacer.flush(), LOUD)
        self.assertEqual(self.pacer.flush(), b"")


def free_port() -> int:
    """A loopback port that nothing is listening on at the moment."""
    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()
    return port


class ServerCase(unittest.TestCase):
    """Runs audio_web.py as a program, with a stand-in for the sound reader behind it."""

    # What the stand-in does: "silent" or "tone" (see fake_sound_reader.py).
    mode = "silent"
    # Extra environment for the server.
    settings: Dict[str, str] = {}

    def setUp(self):
        self.port = free_port()
        environment = dict(
            os.environ,
            RETRO_WEB_PORT=str(self.port),
            RETRO_RELAY=os.path.join(HERE, "fake_sound_reader.py"),
            RETRO_MAX="3",
            FAKE_MODE=self.mode,
            **self.settings,
        )
        self.server = subprocess.Popen(
            [sys.executable, os.path.join(HERE, "..", "audio_web.py")],
            env=environment,
            stderr=subprocess.DEVNULL,
        )
        # Wait until it accepts connections.
        for _ in range(50):
            try:
                socket.create_connection(("127.0.0.1", self.port), 0.2).close()
                break
            except OSError:
                time.sleep(0.1)

    def tearDown(self):
        self.server.kill()
        self.server.wait()

    def get(
        self, path: str, host: Optional[str] = None, timeout: float = 5
    ) -> Tuple[http.client.HTTPConnection, http.client.HTTPResponse]:
        """Send a GET request; return (the connection, the response)."""
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=timeout)
        connection.putrequest("GET", path, skip_host=True)
        connection.putheader("Host", host or "127.0.0.1:%d" % self.port)
        connection.endheaders()
        return connection, connection.getresponse()


class Silent(ServerCase):
    """The server while the guest plays nothing."""

    def test_page_and_headers(self):
        _, response = self.get("/")
        self.assertEqual(response.status, 200)
        self.assertIn(b"<audio", response.read())
        self.assertIn("frame-ancestors 'none'", response.getheader("Content-Security-Policy"))
        self.assertEqual(response.getheader("X-Frame-Options"), "DENY")
        self.assertEqual(response.getheader("Cross-Origin-Resource-Policy"), "same-origin")

    def test_other_host_name_is_refused(self):
        _, response = self.get("/", host="evil.example:%d" % self.port)
        self.assertEqual(response.status, 421)

    def test_listener_cap_and_slots_come_back_after_listeners_leave_during_silence(self):
        listeners = [self.get("/pcm") for _ in range(3)]
        self.assertEqual([response.status for _, response in listeners], [200, 200, 200])
        fourth, response = self.get("/pcm")
        self.assertEqual(response.status, 503)
        fourth.close()
        for connection, response in listeners:
            response.close()
            connection.close()
        # The server checks once a second whether a listener is still there.
        time.sleep(2.5)
        fifth, response = self.get("/pcm")
        self.assertEqual(response.status, 200)
        fifth.close()


class Tone(ServerCase):
    """The server while the guest plays a steady tone, with a long head start configured."""

    mode = "tone"
    settings = {"RETRO_PREFILL": "30"}

    def test_pcm_stream_flows(self):
        connection, response = self.get("/pcm")
        self.assertEqual(response.status, 200)
        self.assertEqual(len(response.read(40000)), 40000)
        connection.close()

    @unittest.skipUnless(shutil.which("lame"), "lame is not installed")
    def test_mp3_stream_starts_even_with_a_long_head_start(self):
        connection, response = self.get("/mp3", timeout=15)
        self.assertEqual(response.status, 200)
        self.assertEqual(response.getheader("Content-Type"), "audio/mpeg")
        self.assertEqual(len(response.read(20000)), 20000)
        connection.close()


class NoLame(ServerCase):
    """The server on a machine without the lame program."""

    settings = {"RETRO_LAME": "/nonexistent/lame"}

    def test_missing_lame_is_reported(self):
        _, response = self.get("/mp3")
        self.assertEqual(response.status, 503)
        self.assertIn(b"lame", response.read())


if __name__ == "__main__":
    unittest.main()
