#!/usr/bin/env python3
"""Tests for audio_web.py: the pacing logic on its own, and the web server with a stand-in for the sound reader.

    python3 -m unittest discover -s tests -v
"""
import http.client, os, shutil, socket, subprocess, sys, time, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
import audio_web as W

RATE = W.RATE
CHUNK = 4096
loud = (b"\x00\x40" * 2) * (CHUNK // 4)          # peak 16384
soft = (b"\x10\x00" * 2) * (CHUNK // 4)          # peak 16


def play(pacer, chunk, seconds, now):
    """Feed real-time sound for a while; returns (bytes out, new clock)."""
    out = 0
    for _ in range(int(seconds * RATE / CHUNK)):
        now += CHUNK / RATE; out += len(pacer.feed(chunk, now))
    return out, now


class PacerTests(unittest.TestCase):
    def test_steady_sound_passes_through_unchanged(self):
        p = W.Pacer(); fills = []; p.log = fills.append
        out, now = play(p, loud, 5, 100.0)
        out += len(p.flush())
        self.assertEqual(out, int(5 * RATE / CHUNK) * CHUNK); self.assertEqual(fills, [])

    def test_short_stall_inside_loud_sound_is_not_filled(self):
        p = W.Pacer(); fills = []; p.log = fills.append
        _, now = play(p, loud, 2, 0.0)
        now += 0.8                                # the guest stopped for 0.8 s, then carries on, still loud
        play(p, loud, 3, now)
        self.assertEqual(fills, [])

    def test_stall_is_paid_back_once_the_sound_is_quiet(self):
        p = W.Pacer(); fills = []; p.log = fills.append
        _, now = play(p, loud, 2, 0.0)
        now += 0.8
        _, now = play(p, loud, 1, now)
        before = p.sent
        out, now = play(p, soft, 1, now)
        self.assertEqual(len(fills), 1)
        extra = p.sent - before - int(1 * RATE / CHUNK) * CHUNK + CHUNK      # one chunk is always held back
        self.assertGreater(extra, 0.6 * RATE); self.assertLess(extra, 0.9 * RATE)

    def test_fill_is_capped_and_forced_when_two_seconds_are_missing(self):
        p = W.Pacer(); fills = []; p.log = fills.append
        _, now = play(p, loud, 1, 0.0)
        now += 3.0
        before = p.sent
        p.feed(loud, now + CHUNK / RATE)
        self.assertEqual(len(fills), 1)
        self.assertLessEqual(p.sent - before, RATE * 1.0 + 2 * CHUNK)        # at most one second at a time

    def test_long_silence_is_not_filled_at_all(self):
        p = W.Pacer(); fills = []; p.log = fills.append
        _, now = play(p, loud, 1, 0.0)
        now += 3600.0                             # the guest played nothing for an hour
        before = p.sent
        play(p, soft, 2, now)
        self.assertEqual(fills, [])
        self.assertLess(p.sent - before, 2 * RATE + 2 * CHUNK)

    def test_flush_hands_out_the_last_chunk(self):
        p = W.Pacer()
        self.assertEqual(p.feed(loud, 1.0), b"")
        self.assertEqual(p.flush(), loud); self.assertEqual(p.flush(), b"")


def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); n = s.getsockname()[1]; s.close(); return n


class ServerTests(unittest.TestCase):
    mode = "silent"; extra = {}

    def setUp(self):
        self.port = free_port()
        env = dict(os.environ, RETRO_WEB_PORT=str(self.port), RETRO_RELAY=os.path.join(HERE, "fake_relay.py"),
                   FAKE_MODE=self.mode, RETRO_MAX="3", **self.extra)
        self.srv = subprocess.Popen([sys.executable, os.path.join(HERE, "..", "audio_web.py")], env=env, stderr=subprocess.DEVNULL)
        for _ in range(50):
            try: socket.create_connection(("127.0.0.1", self.port), 0.2).close(); break
            except OSError: time.sleep(0.1)

    def tearDown(self):
        self.srv.kill(); self.srv.wait()

    def get(self, path, host=None, timeout=5):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=timeout)
        c.putrequest("GET", path, skip_host=True); c.putheader("Host", host or "127.0.0.1:%d" % self.port); c.endheaders()
        return c, c.getresponse()


class Silent(ServerTests):
    def test_page_and_headers(self):
        c, r = self.get("/")
        self.assertEqual(r.status, 200); self.assertIn(b"<audio", r.read())
        self.assertIn("frame-ancestors 'none'", r.getheader("Content-Security-Policy"))
        self.assertEqual(r.getheader("X-Frame-Options"), "DENY")
        self.assertEqual(r.getheader("Cross-Origin-Resource-Policy"), "same-origin")

    def test_other_host_name_is_refused(self):
        c, r = self.get("/", host="evil.example:%d" % self.port)
        self.assertEqual(r.status, 421)

    def test_listener_cap_and_slots_come_back_after_listeners_leave_during_silence(self):
        held = [self.get("/pcm") for _ in range(3)]
        self.assertEqual([r.status for _, r in held], [200, 200, 200])
        c4, r4 = self.get("/pcm"); self.assertEqual(r4.status, 503); c4.close()
        for c, r in held: r.close(); c.close()
        time.sleep(2.5)                           # the server checks once a second
        c5, r5 = self.get("/pcm"); self.assertEqual(r5.status, 200); c5.close()


class Tone(ServerTests):
    mode = "tone"; extra = {"RETRO_PREFILL": "30"}

    def test_pcm_stream_flows(self):
        c, r = self.get("/pcm"); self.assertEqual(r.status, 200)
        self.assertEqual(len(r.read(40000)), 40000); c.close()

    @unittest.skipUnless(shutil.which("lame"), "lame is not installed")
    def test_mp3_stream_starts_even_with_a_long_head_start(self):
        c, r = self.get("/mp3", timeout=15); self.assertEqual(r.status, 200)
        self.assertEqual(r.getheader("Content-Type"), "audio/mpeg")
        self.assertEqual(len(r.read(20000)), 20000); c.close()


class NoLame(ServerTests):
    extra = {"RETRO_LAME": "/nonexistent/lame"}

    def test_missing_lame_is_reported(self):
        c, r = self.get("/mp3"); self.assertEqual(r.status, 503); self.assertIn(b"lame", r.read())


del ServerTests

if __name__ == "__main__":
    unittest.main()
