"""Tests for audio_web.py: its pacing logic alone, and the web server with a stand-in sound source.

    python3 -m unittest discover -s tests -v
"""
from __future__ import annotations

import array
import http.client
import math
import os
import shutil
import socket
import subprocess
import sys
import time
import unittest
from random import Random
from typing import Dict, List, Optional, Tuple

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
import audio_web  # noqa: E402

RATE = audio_web.RATE
FRAME = audio_web.FRAME
FRAMES = audio_web.SAMPLE_RATE
CHUNK = 4096
# One chunk of loud sound (every sample 16384) and one of silence (every sample 16).
LOUD = (b"\x00\x40" * 2) * (CHUNK // 4)
SILENT = (b"\x10\x00" * 2) * (CHUNK // 4)
# The loudest sample of the test tones, and how sharply such a tone bends at most from one
# sample to the next two (a click bends far more sharply).
LEVEL = 8000
HERTZ = 440.0
BEND = LEVEL * (2 * math.pi * HERTZ / FRAMES) ** 2


def tone(seconds: float, right: bool = True) -> bytes:
    """A 440 Hz tone as 16-bit stereo sound; with right=False the right side is silent."""
    values = array.array("h")
    for frame in range(int(seconds * FRAMES)):
        value = int(LEVEL * math.sin(2 * math.pi * HERTZ * frame / FRAMES))
        values.append(value)
        values.append(value if right else 0)
    if sys.byteorder != "little":
        values.byteswap()
    return values.tobytes()


def opposite(sound: bytes) -> bytes:
    """The same sound with its right side turned over: left and right add up to nothing."""
    values = audio_web.samples(sound, 2)
    for at in range(1, len(values), 2):
        values[at] = -values[at]
    if sys.byteorder != "little":
        values.byteswap()
    return values.tobytes()


def noise(seconds: float) -> bytes:
    """Loud noise, the same on both sides and the same every time."""
    random = Random(1)
    values = array.array("h")
    for _ in range(int(seconds * FRAMES)):
        value = random.randint(-LEVEL, LEVEL)
        values.append(value)
        values.append(value)
    if sys.byteorder != "little":
        values.byteswap()
    return values.tobytes()


def side(sound: bytes, right: bool) -> array.array[int]:
    """The left or the right samples of 16-bit stereo sound."""
    return audio_web.samples(sound, 2)[1 if right else 0::2]


def sharpest_bend(values: array.array[int]) -> int:
    """The largest change of direction between three samples in a row."""
    return max(
        abs(values[at + 1] - 2 * values[at] + values[at - 1]) for at in range(1, len(values) - 1)
    )


def quietest_stretch(values: array.array[int], frames: int) -> int:
    """The loudest sample of the quietest stretch of that many frames."""
    return min(
        max(abs(value) for value in values[at:at + frames])
        for at in range(0, len(values) - frames, frames)
    )


def play(pacer: audio_web.Pacer, chunk: bytes, seconds: float, now: float) -> Tuple[int, float]:
    """Feed sound at the speed it plays for a while; return (bytes that came out, the time)."""
    out = 0
    for _ in range(int(seconds * RATE / CHUNK)):
        now += CHUNK / RATE
        out += len(pacer.feed(chunk, now))
    return out, now


def play_sound(
    pacer: audio_web.Pacer, sound: bytes, now: float, size: int = CHUNK
) -> Tuple[bytes, float]:
    """Feed a piece of sound at the speed it plays; return (what came out, the time)."""
    out = b""
    for at in range(0, len(sound), size):
        chunk = sound[at:at + size]
        now += len(chunk) / RATE
        out += pacer.feed(chunk, now)
    return out, now


def chunks_in(seconds: float) -> int:
    """The bytes of sound that whole chunks make in that many seconds."""
    return int(seconds * RATE / CHUNK) * CHUNK


class PacerTests(unittest.TestCase):
    """How the Pacer pays lost time back: by silence, by saying a slice twice, or not at all."""

    def setUp(self):
        self.lines: List[str] = []
        self.pacer = audio_web.Pacer(self.lines.append)

    def test_steady_sound_passes_through_unchanged(self):
        sound = tone(5)
        out, _ = play_sound(self.pacer, sound, 100.0)
        out += self.pacer.flush()
        self.assertEqual(out, sound)
        self.assertEqual(self.lines, [])

    def test_a_stall_inside_a_tone_is_paid_back_without_a_silence_or_a_click(self):
        sound = tone(12)
        cut = chunks_in(2)
        out, now = play_sound(self.pacer, sound[:cut], 0.0)
        # The guest stops for half a second, then carries on where it stopped.
        more, _ = play_sound(self.pacer, sound[cut:], now + 0.5)
        out += more + self.pacer.flush()
        added = (len(out) - len(sound)) / RATE
        # All of it but the BEHIND seconds that are never paid back.
        self.assertGreater(added, 0.5 - audio_web.Pacer.BEHIND - 0.03)
        self.assertLess(added, 0.5)
        left = side(out, False)
        # Still one clean tone: never 2 ms without a loud sample, and no bend sharper than its own.
        self.assertGreater(quietest_stretch(left, FRAMES // 500), LEVEL // 4)
        self.assertLess(sharpest_bend(left), 2 * BEND + 4)
        self.assertEqual(len(self.lines), 1)
        self.assertIn("stretched by", self.lines[0])

    def test_the_time_is_paid_back_about_a_tenth_slower(self):
        sound = tone(8)
        cut = chunks_in(1)
        _, now = play_sound(self.pacer, sound[:cut], 0.0)
        before = self.pacer.sent
        # Two seconds of sound after a stall of half a second.
        play_sound(self.pacer, sound[cut:cut + chunks_in(2)], now + 0.5)
        added = (self.pacer.sent - before - chunks_in(2) + CHUNK) / RATE
        self.assertGreater(added, 0.1)
        self.assertLess(added, 0.3)

    def test_a_repeated_slice_is_whole_waves_of_the_tone(self):
        sound = tone(1)
        cut = chunks_in(0.5)
        play_sound(self.pacer, sound[:cut + CHUNK], 0.0)
        # The chunk now held back is sound[cut:cut + CHUNK].
        piece = self.pacer.repeat(0.5)
        frames = len(piece) // FRAME
        self.assertGreaterEqual(frames, audio_web.Pacer.SHORT)
        self.assertLessEqual(frames, audio_web.Pacer.LONG)
        wave = FRAMES / HERTZ
        off = frames % wave
        self.assertLess(min(off, wave - off), 1.5)
        joined = side(sound[:cut] + piece + sound[cut:], False)
        self.assertLess(sharpest_bend(joined), 2 * BEND + 4)

    def test_sides_that_are_each_others_opposite_are_not_taken_for_silence(self):
        sound = opposite(tone(1))
        cut = chunks_in(0.5)
        play_sound(self.pacer, sound[:cut + CHUNK], 0.0)
        piece = self.pacer.repeat(0.5)
        frames = len(piece) // FRAME
        self.assertGreaterEqual(frames, audio_web.Pacer.SHORT)
        # Whole waves again. Added up, the two sides are silence, which any slice would fit.
        wave = FRAMES / HERTZ
        off = frames % wave
        self.assertLess(min(off, wave - off), 1.5)
        joined = sound[:cut] + piece + sound[cut:]
        for right in (False, True):
            self.assertLess(sharpest_bend(side(joined, right)), 2 * BEND + 4)
            self.assertGreater(quietest_stretch(side(joined, right), FRAMES // 500), LEVEL // 4)

    def test_small_chunks_pass_through_unchanged(self):
        sound = tone(3)
        out, _ = play_sound(self.pacer, sound, 100.0, 1024)
        out += self.pacer.flush()
        self.assertEqual(out, sound)
        self.assertEqual(self.lines, [])

    def test_a_stall_is_paid_back_when_the_sound_comes_in_small_chunks_too(self):
        sound = tone(12)
        # Chunks of 1024 bytes: shorter than what a repeated slice is faded into.
        self.assertLess(1024, audio_web.Pacer.BLEND * FRAME)
        cut = 1024 * 344
        out, now = play_sound(self.pacer, sound[:cut], 0.0, 1024)
        more, _ = play_sound(self.pacer, sound[cut:], now + 0.5, 1024)
        out += more + self.pacer.flush()
        added = (len(out) - len(sound)) / RATE
        self.assertGreater(added, 0.5 - audio_web.Pacer.BEHIND - 0.03)
        self.assertLess(added, 0.5)
        left = side(out, False)
        self.assertGreater(quietest_stretch(left, FRAMES // 500), LEVEL // 4)
        self.assertLess(sharpest_bend(left), 2 * BEND + 4)
        self.assertEqual(len(self.lines), 1)
        self.assertIn("stretched by", self.lines[0])

    def test_sound_that_was_only_held_up_and_arrives_in_one_piece_is_left_alone(self):
        sound = tone(4)
        cut = chunks_in(2)
        out, now = play_sound(self.pacer, sound[:cut], 0.0)
        # Nothing comes for 0.25 s; then all of that sound at once, and the rest as it plays.
        held_up = chunks_in(0.25)
        now += held_up / RATE
        for at in range(cut, cut + held_up, CHUNK):
            out += self.pacer.feed(sound[at:at + CHUNK], now)
        more, _ = play_sound(self.pacer, sound[cut + held_up:], now)
        out += more + self.pacer.flush()
        self.assertEqual(out, sound)
        self.assertEqual(self.lines, [])

    def test_noise_is_left_alone_until_a_second_is_owed(self):
        sound = noise(9)
        cut = chunks_in(1)
        out, now = play_sound(self.pacer, sound[:cut], 0.0)
        # Half a second owed: no slice of noise is like the noise that follows, so none is repeated.
        more, now = play_sound(self.pacer, sound[cut:cut + chunks_in(3)], now + 0.5)
        self.assertEqual(out + more, sound[:cut + chunks_in(3) - CHUNK])
        # A second and a half owed: now a slice that is merely not opposite will do.
        before = self.pacer.sent
        rest = sound[cut + chunks_in(3):]
        play_sound(self.pacer, rest, now + 1.0)
        self.assertGreater(self.pacer.sent - before - len(rest), 0.3 * RATE)
        self.assertEqual([line for line in self.lines if "filled" in line], [])

    def test_a_stall_is_paid_back_in_one_piece_while_nothing_is_playing(self):
        _, now = play(self.pacer, SILENT, 2, 0.0)
        now += 0.8
        before = self.pacer.sent
        play(self.pacer, SILENT, 0.5, now)
        self.assertEqual(len(self.lines), 1)
        self.assertIn("while nothing was playing", self.lines[0])
        # What went out beyond the chunks of silence themselves.
        extra = self.pacer.sent - before - chunks_in(0.5)
        self.assertGreater(extra, 0.7 * RATE)
        self.assertLess(extra, 0.8 * RATE)

    def test_silence_goes_into_the_sound_only_when_two_seconds_are_owed(self):
        _, now = play(self.pacer, LOUD, 1, 0.0)
        now += 3.0
        before = self.pacer.sent
        out = b""
        # The sound has to stay late for a moment (SETTLE) first. Should the silence never
        # come, the loop ends too, and the test fails on the next line.
        while not self.lines and now < 1 + 3.0 + 0.3:
            now += CHUNK / RATE
            out = self.pacer.feed(LOUD, now)
        self.assertLess(now, 1 + 3.0 + 0.3)
        self.assertEqual(len(self.lines), 1)
        self.assertIn("inside the sound", self.lines[0])
        # At most one second of silence at a time, and the chunk before it is faded out.
        self.assertLessEqual(self.pacer.sent - before, RATE * 1.0 + chunks_in(0.3))
        self.assertEqual(out[len(out) - 8:], bytes(8))
        self.assertLess(audio_web.peak(out[CHUNK - 8:CHUNK]), 200)

    def test_long_silence_is_not_filled_at_all(self):
        _, now = play(self.pacer, LOUD, 1, 0.0)
        # The guest plays nothing for an hour.
        now += 3600.0
        before = self.pacer.sent
        play(self.pacer, SILENT, 2, now)
        self.assertEqual(self.lines, [])
        self.assertLess(self.pacer.sent - before, 2 * RATE + 2 * CHUNK)

    def test_left_stays_left_and_right_stays_right(self):
        sound = tone(6, right=False)
        cut = chunks_in(1)
        out, now = play_sound(self.pacer, sound[:cut], 0.0)
        more, _ = play_sound(self.pacer, sound[cut:], now + 0.4)
        out += more + self.pacer.flush()
        self.assertGreater(len(out), len(sound))
        self.assertEqual(len(out) % FRAME, 0)
        self.assertEqual(max(side(out, True)), 0)
        self.assertEqual(min(side(out, True)), 0)

    def test_chunks_that_end_inside_a_frame_are_put_together(self):
        sound = tone(6, right=False)
        cut = 4093 * 43
        # Chunks of 4093 bytes: nearly all of them end in the middle of a frame.
        out, now = play_sound(self.pacer, sound[:cut], 0.0, 4093)
        more, _ = play_sound(self.pacer, sound[cut:], now + 0.4, 4093)
        out += more + self.pacer.flush()
        self.assertGreater(len(out), len(sound))
        self.assertEqual(max(side(out, True)), 0)
        self.assertEqual(min(side(out, True)), 0)
        self.assertLess(sharpest_bend(side(out, False)), 2 * BEND + 4)

    def test_flush_hands_out_the_last_chunk_and_the_bytes_of_an_unfinished_frame(self):
        self.assertEqual(self.pacer.feed(LOUD + b"\x01\x02", 1.0), b"")
        self.assertEqual(self.pacer.flush(), LOUD + b"\x01\x02")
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
