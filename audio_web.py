#!/usr/bin/env python3
"""Sound of a QEMU guest as a small web page, for a phone that shows the picture in another app.

Listens on 127.0.0.1 only. Each listener gets its own run of qemu_vnc_audio.py (which asks QEMU's
loopback display for the audio only and can send no keys or mouse events). Nothing is read from
the request except its path and its Host header. The volume is never changed. The raw stream is the
guest's sound as it comes; the MP3 stream also pays back the time the guest loses (see Pacer).

  /       the page (two ways to play: low delay, or an ordinary audio stream that keeps playing
          in the background)
  /pcm    raw sound, signed 16-bit little-endian, stereo, 44100 Hz, endless
  /mp3    the same as an MP3 stream (needs the lame program)
  /ok     the word ok

Environment: RETRO_WEB_PORT (default 8610), RETRO_VNC_PORT (5910), RETRO_MAX (listeners, 3),
RETRO_PREFILL (seconds of silence at the start of the MP3 stream, 3), RETRO_LAME (path of lame;
default: found on PATH), RETRO_RELAY (path of qemu_vnc_audio.py; default: next to this file),
RETRO_HOSTS (extra names, comma separated, that the page may be asked for, for example the name a
reverse proxy uses; "*" accepts any).
"""
from __future__ import annotations

import array
import os
import re
import select
import shutil
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import IO, Callable, List, Optional, Tuple

PORT = int(os.environ.get("RETRO_WEB_PORT", "8610"))
MAX = int(os.environ.get("RETRO_MAX", "3"))
# Seconds of silence at the start of the MP3 stream.
PREFILL = float(os.environ.get("RETRO_PREFILL", "3"))

HERE = os.path.dirname(os.path.abspath(__file__))
# The command that reads the guest's sound. Each listener gets a run of its own.
RELAY = [
    sys.executable,
    os.environ.get("RETRO_RELAY", os.path.join(HERE, "qemu_vnc_audio.py")),
    "--port",
    os.environ.get("RETRO_VNC_PORT", "5910"),
    "--wait",
]
LAME_BIN = os.environ.get("RETRO_LAME") or shutil.which("lame") or "/usr/bin/lame"
# Raw 16-bit sound in, mono MP3 at a constant 96 kbit/s out, handed on as soon as it is made.
LAME = [
    LAME_BIN, "--quiet",
    "-r", "-s", "44.1", "--bitwidth", "16", "--signed", "--little-endian",
    "-m", "m", "-a", "--cbr", "-b", "96", "--nores", "-q", "7", "--flush",
    "-", "-",
]

# The names the page answers under: its own loopback names, and any listed in RETRO_HOSTS.
HOSTS = {name.strip().lower() for name in os.environ.get("RETRO_HOSTS", "").split(",")}
HOSTS.discard("")
HOSTS |= {"127.0.0.1:%d" % PORT, "localhost:%d" % PORT, "[::1]:%d" % PORT}

# What the page may do in the browser: its own inline script and style, and requests to itself.
CSP = (
    "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
    "connect-src 'self'; media-src 'self'; "
    "frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
)

SAMPLE_RATE = 44100
# One frame is a left and a right sample of two bytes each.
FRAME = 4
# Bytes of sound per second.
RATE = SAMPLE_RATE * FRAME

# One place for each listener that may be connected at the same time.
slots = threading.BoundedSemaphore(max(MAX, 1))

PAGE = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Guest sound</title>
<style>
  body {
    font: 17px/1.45 -apple-system, system-ui, sans-serif;
    margin: 0;
    padding: 22px;
    background: #008080;
    color: #fff;
  }
  main {
    max-width: 30em;
    margin: auto;
    background: #c0c0c0;
    color: #000;
    border: 2px solid;
    border-color: #fff #404040 #404040 #fff;
    padding: 0 0 14px;
  }
  h1 {
    font-size: 17px;
    margin: 0 0 12px;
    padding: 6px 10px;
    background: #000080;
    color: #fff;
  }
  p, div.row {
    margin: 10px 14px;
  }
  button {
    font: inherit;
    padding: 10px 14px;
    margin: 4px 6px 4px 0;
    background: #c0c0c0;
    color: #000;
    border: 2px solid;
    border-color: #fff #404040 #404040 #fff;
    min-width: 9em;
  }
  button:active {
    border-color: #404040 #fff #fff #404040;
  }
  #state {
    font-weight: 600;
  }
  small {
    color: #333;
  }
</style>
</head>
<body>
<main>
<h1>Guest sound</h1>
<p id="state">Stopped.</p>
<div class="row"><button id="low">Play, low delay</button><button
  id="bg">Play, background</button><button id="stop">Stop</button></div>
<p><small><b>Low delay</b> is closest to the picture but may go silent when this page is not in
front.
<b>Background</b> keeps playing behind other apps but runs a few seconds late. Start one, then
switch to your viewer app.</small></p>
<p><small id="info"></small></p>
<audio id="a" preload="none"></audio>
</main>
<script>
"use strict";
const $ = id => document.getElementById(id), state = $("state"), info = $("info"), el = $("a");
let ctx = null, abort = null, timer = null;

// Stop the low-delay player: its request, its audio output and its status line.
function quiet() {
  if (abort) {
    abort.abort();
    abort = null;
  }
  if (ctx) {
    ctx.close();
    ctx = null;
  }
  if (timer) {
    clearInterval(timer);
    timer = null;
  }
}

function stop() {
  quiet();
  el.pause();
  el.removeAttribute("src");
  el.load();
  state.textContent = "Stopped.";
  info.textContent = "";
}

// Low delay: fetch the raw sound and schedule each piece a little ahead of "now".
async function low() {
  stop();
  const AC = window.AudioContext || window.webkitAudioContext;
  ctx = new AC({sampleRate: 44100, latencyHint: "interactive"});
  await ctx.resume();
  abort = new AbortController();
  state.textContent = "Connecting...";
  const TARGET = 0.12, MAXAHEAD = 0.6;
  let next = 0, rest = new Uint8Array(0), dropped = 0, got = 0;
  timer = setInterval(() => {
    if (!ctx) return;
    const ahead = Math.max(0, next - ctx.currentTime),
      out = (ctx.outputLatency || ctx.baseLatency || 0);
    info.textContent = "Buffered " + Math.round(ahead * 1000) + " ms + output " +
      Math.round(out * 1000) + " ms; skipped " + dropped + " pieces to stay close.";
  }, 500);
  try {
    const r = await fetch("pcm", {signal: abort.signal, cache: "no-store"});
    if (!r.ok) throw new Error("server said " + r.status);
    const rd = r.body.getReader();
    state.textContent = "Playing (low delay). Silence is normal while the guest makes no sound.";
    for (;;) {
      const {done, value} = await rd.read();
      if (done) break;
      // Keep the bytes of an unfinished frame for the next round.
      let buf = new Uint8Array(rest.length + value.length);
      buf.set(rest);
      buf.set(value, rest.length);
      const frames = buf.length >> 2;
      rest = buf.slice(frames * 4);
      if (!frames) continue;
      got += frames;
      const now = ctx.currentTime;
      if (next < now + 0.02) next = now + TARGET;
      // Too much queued already: skip this piece to stay close to the picture.
      if (next - now > MAXAHEAD) {
        dropped++;
        continue;
      }
      const ab = ctx.createBuffer(2, frames, 44100),
        l = ab.getChannelData(0),
        rr = ab.getChannelData(1),
        dv = new DataView(buf.buffer, 0, frames * 4);
      for (let i = 0; i < frames; i++) {
        l[i] = dv.getInt16(i * 4, true) / 32768;
        rr[i] = dv.getInt16(i * 4 + 2, true) / 32768;
      }
      const s = ctx.createBufferSource();
      s.buffer = ab;
      s.connect(ctx.destination);
      s.start(next);
      next += frames / 44100;
    }
    quiet();
    info.textContent = "";
    state.textContent = "The sound stream ended. Press play to reconnect.";
  } catch (e) {
    if (e.name !== "AbortError") {
      quiet();
      info.textContent = "";
      state.textContent = "Stopped: " + e.message;
    }
  }
}

// Background: an ordinary audio element playing the MP3 stream.
function bg() {
  stop();
  el.src = "mp3?" + Date.now();
  state.textContent = "Connecting...";
  el.play().then(() => {
    state.textContent =
      "Playing (background stream). Expect it a few seconds behind the picture.";
  }).catch(e => {
    state.textContent =
      "Could not start (is the lame program installed on the server?): " + e.message;
  });
}

$("low").onclick = low;
$("bg").onclick = bg;
$("stop").onclick = stop;
el.onended = () => {
  state.textContent = "The sound stream ended. Press play to reconnect.";
};
</script>
</body>
</html>
""".encode()


def gone(connection: socket.socket) -> bool:
    """True when the listener has closed its side.

    A listener sends nothing after its request, so a readable socket means a closed one.
    """
    try:
        if not select.select([connection], [], [], 0)[0]:
            return False
        return connection.recv(1, socket.MSG_PEEK | socket.MSG_DONTWAIT) == b""
    except (BlockingIOError, InterruptedError):
        return False
    except OSError:
        return True


def pipe_of(end: Optional[IO[bytes]]) -> IO[bytes]:
    """One end of a pipe to a program started here; an error if it was started without one."""
    if end is None:
        raise ValueError("the program was started without this pipe")
    return end


def samples(sound: bytes, per_group: int) -> array.array[int]:
    """The whole groups of 16-bit samples in a piece of sound, as numbers."""
    values = array.array("h")
    values.frombytes(sound[:len(sound) - len(sound) % (2 * per_group)])
    if sys.byteorder != "little":
        values.byteswap()
    return values


def peak(sound: bytes) -> int:
    """The loudest sample in a piece of 16-bit sound, 0 to 32768."""
    values = samples(sound, 1)
    return max(max(values), -min(values)) if values else 0


def fade(sound: bytes, up: bool) -> bytes:
    """Fade a piece of 16-bit stereo sound in (up) or out."""
    values = samples(sound, 2)
    frames = len(values) // 2
    for i in range(frames):
        share = (i if up else frames - 1 - i) / frames
        values[2 * i] = int(values[2 * i] * share)
        values[2 * i + 1] = int(values[2 * i + 1] * share)
    if sys.byteorder != "little":
        values.byteswap()
    return values.tobytes()


def both(sound: bytes, step: int) -> List[int]:
    """The left and the right sample of every step-th frame of 16-bit stereo sound, in a row.

    The two sides are kept apart and not added up: sides that are each other's opposite would
    add up to silence, and silence is like everything (see likeness).
    """
    values = samples(sound, 2)
    return [values[at + side] for at in range(0, len(values), 2 * step) for side in (0, 1)]


def likeness(one: List[int], other: List[int], energy: int) -> float:
    """How alike two pieces of sound are: 1 the same, 0 unrelated, below 0 opposite.

    energy is the sum of the squares of both. A piece that has the right shape but another
    loudness scores lower, so a soft slice is not taken for a loud one.
    """
    if energy == 0:
        return 1.0
    return 2 * sum(map(int.__mul__, one, other)) / energy


class Pacer:
    """Pays back the time the guest loses, so that the listener's cushion lasts.

    Measured: while the guest is busy its sound stops for 0.2 to 1 s and then goes on where it
    stopped (nothing is lost, it is late for good). Sent as it comes, that empties the player's
    cushion. The time owed is paid back in the way that is heard least:

    - While nothing is playing (SILENT), the silence is made longer.
    - While something is playing, a slice of 12 to 30 ms that was just sent is sent once more,
      at a place where it fits the sound that follows (see repeat()), at most once every EVERY
      seconds of sound. The sound runs a few percent slower until the time is paid back (7 to
      8 % in the recordings this was tried on); nothing is cut out and there is no gap.
      (Before, a silence went into the music as soon as only background music was playing:
      heard as a hole.)
    - Only when more than FORCE seconds are owed does a silence go into whatever is playing,
      faded out and in, at most FILL_MAX seconds at a time.

    Nothing is paid back before the sound has been late for SETTLE seconds: when QEMU itself
    halts for a moment (measured: 0.23 s for a screenshot through its monitor), the missing
    sound arrives in one piece right afterwards and nothing is owed. After RESTART seconds
    without sound (the guest was silent or stopped: QEMU sends nothing then) nothing is paid
    back either: the clock starts again.

    feed(chunk, now) returns the bytes to send on. One chunk is always held back: a repeated
    slice goes in before it, and a fade-out can be applied to it. Chunks shorter than BLEND
    frames are put together first, so that there is always enough to fade a slice into.
    """

    # A chunk whose loudest sample is below this is silence: nothing is playing.
    SILENT = 32
    # Seconds of silence in a row before lost time is paid back by making it longer.
    SILENT_FOR = 0.12
    # Seconds that must be owed before anything is paid back.
    BEHIND = 0.15
    # Seconds they must have been owed: sound that is only held up arrives within that time.
    SETTLE = 0.2
    # Seconds left unpaid by a silence, so that it never overshoots.
    KEEP = 0.05
    # Seconds of sound between two repeated slices (they are about 20 ms long).
    EVERY = 0.25
    # Seconds of sound before another place is tried, after one where no slice fitted.
    RETRY = 0.03
    # How alike (see likeness) a slice must be to the sound that follows it.
    LIKE = 0.6
    # Seconds owed from which any slice that is not opposite will do, twice as often.
    LATE = 1.0
    # Seconds owed at which silence goes into whatever is playing.
    FORCE = 2.0
    # The longest single silence, in seconds.
    FILL_MAX = 1.0
    # Seconds without sound after which the clock starts again instead.
    RESTART = 5.0
    # Frames over which a repeated slice is faded in.
    BLEND = SAMPLE_RATE * 8 // 1000
    # The shortest and the longest slice, in frames.
    SHORT = SAMPLE_RATE * 12 // 1000
    LONG = SAMPLE_RATE * 30 // 1000
    # Every THIN-th frame is looked at when the start of a slice is first searched for.
    THIN = 4

    def __init__(self, log: Optional[Callable[[str], None]] = None) -> None:
        """Start with nothing sent; log, if given, is called with a line for each payment."""
        self.sent = 0
        self.started: Optional[float] = None
        # When the sound was first found to be late, if it still is.
        self.late_since: Optional[float] = None
        self.held = b""
        # Bytes at the end of a chunk that are not a whole frame yet.
        self.rest = b""
        # The last LONG + BLEND frames sent: where repeated slices are taken from.
        self.past = b""
        # Frames of silence in a row, up to and including the held chunk.
        self.silent = 0
        # Frames of sound still to pass before the next slice may be repeated.
        self.wait = 0
        # Slices repeated, and their frames, since the time owed was last paid back.
        self.slices = 0
        self.stretched = 0
        self.log = log

    def say(self, line: str) -> None:
        """Hand a line to the log, if there is one."""
        if self.log:
            self.log(line)

    def feed(self, chunk: bytes, now: float) -> bytes:
        """Take the next chunk of sound; return what should be sent on now."""
        chunk = self.rest + chunk
        whole = len(chunk) - len(chunk) % FRAME
        self.rest = chunk[whole:]
        chunk = chunk[:whole]
        if not chunk:
            return b""
        if self.started is None:
            self.started = now - len(chunk) / RATE
        behind = (now - self.started) * RATE - self.sent - len(self.held)
        if behind > RATE * self.RESTART:
            # A long silence, not a stall: do not pay it back, start the clock again.
            self.started = now - (self.sent + len(self.held) + len(chunk)) / RATE
            behind = 0
        owed = behind / RATE
        level = peak(chunk)
        if 0 < len(self.held) < self.BLEND * FRAME:
            # Too short to fade a repeated slice into: wait for more.
            self.silent = self.silent + len(chunk) // FRAME if level < self.SILENT else 0
            self.held += chunk
            return b""
        out = self.held
        self.wait -= len(out) // FRAME
        if not out or owed <= self.BEHIND:
            self.late_since = None
            self.paid()
        elif self.late_since is None:
            self.late_since = now
        elif now - self.late_since >= self.SETTLE:
            out, chunk = self.pay(out, chunk, owed)
        self.silent = self.silent + len(chunk) // FRAME if level < self.SILENT else 0
        self.held = chunk
        self.sent += len(out)
        self.past = (self.past + out)[-(self.LONG + self.BLEND) * FRAME:]
        return out

    def pay(self, out: bytes, chunk: bytes, owed: float) -> Tuple[bytes, bytes]:
        """Pay back some of what is owed.

        out is the chunk that was held back and chunk the one that has just come. Returns what
        goes out now and the chunk to hold back, which are those two unless a silence is faded
        into the sound.
        """
        if self.silent >= self.SILENT_FOR * SAMPLE_RATE:
            pad = self.silence(owed)
            self.say("filled %d ms while nothing was playing" % (pad * 1000 // RATE))
            return out + bytes(pad), chunk
        if owed > self.FORCE:
            pad = self.silence(owed)
            self.say("filled %d ms inside the sound: %.1f s were owed" % (pad * 1000 // RATE, owed))
            return fade(out, False) + bytes(pad), fade(chunk, True)
        if self.wait <= 0:
            return self.repeat(owed) + out, chunk
        return out, chunk

    def silence(self, owed: float) -> int:
        """The bytes of silence that pay back what is owed, FILL_MAX seconds at most."""
        return int(min(owed - self.KEEP, self.FILL_MAX) * SAMPLE_RATE) * FRAME

    def paid(self) -> None:
        """Nothing is owed: if slices were repeated to get here, say how much in one line."""
        if self.slices:
            milliseconds = self.stretched * 1000 // SAMPLE_RATE
            slices = "1 slice" if self.slices == 1 else "%d slices" % self.slices
            self.say("stretched by %d ms (%s repeated)" % (milliseconds, slices))
        self.slices = 0
        self.stretched = 0

    def repeat(self, owed: float) -> bytes:
        """A slice of what was just sent, to be sent once more before the held chunk.

        The slice ends where the sound sent so far ends, so the held chunk follows it exactly
        as it followed the first time. Its start is searched for 12 to 30 ms back, where the
        sound looks most like the start of the held chunk. Over its first BLEND frames the start
        of the held chunk fades out and the slice fades in: the listener hears the sound go on
        as if the held chunk had begun, and it turns into the slice without a step.

        Returns b"" where no start is alike enough (LIKE; anything above 0 once LATE seconds
        are owed) or there is not enough sound yet: better to try again a moment later.
        """
        blend = self.BLEND
        end = len(self.past) // FRAME
        self.wait = int(self.RETRY * SAMPLE_RATE)
        if len(self.held) < blend * FRAME or end < self.LONG + blend:
            return b""
        start = self.slice_start(end)
        head = both(self.held[:blend * FRAME], 1)
        head_energy = sum(value * value for value in head)
        nearest = min(start + self.THIN, end - self.SHORT + 1)
        best = -2.0
        for first in range(max(start - self.THIN + 1, end - self.LONG), nearest):
            again = both(self.past[first * FRAME:(first + blend) * FRAME], 1)
            energy = head_energy + sum(value * value for value in again)
            score = likeness(head, again, energy)
            if score > best:
                best = score
                start = first
        late = owed > self.LATE
        if best < (0.01 if late else self.LIKE):
            return b""
        fresh = samples(self.held[:blend * FRAME], 2)
        again_both = samples(self.past[start * FRAME:(start + blend) * FRAME], 2)
        for frame in range(blend):
            share = (frame + 0.5) / blend
            for at in (2 * frame, 2 * frame + 1):
                fresh[at] = int(fresh[at] * (1 - share) + again_both[at] * share)
        if sys.byteorder != "little":
            fresh.byteswap()
        self.wait = int(self.EVERY * SAMPLE_RATE / (2 if late else 1))
        self.slices += 1
        self.stretched += end - start
        return fresh.tobytes() + self.past[(start + blend) * FRAME:]

    def slice_start(self, end: int) -> int:
        """The frame in self.past (which is end frames long) where a slice would start best.

        A first search that looks at every THIN-th frame only; repeat() then looks closely
        at the frames around the answer.
        """
        thin = self.THIN
        head = both(self.held[:self.BLEND * FRAME], thin)
        past = both(self.past, thin)
        squares = [0]
        for value in past:
            squares.append(squares[-1] + value * value)
        head_energy = sum(value * value for value in head)
        best = -2.0
        best_start = end - self.SHORT
        first = end - self.LONG
        first += -first % thin
        for start in range(first, end - self.SHORT + 1, thin):
            # Two numbers for each frame that is looked at: its left and its right sample.
            at = 2 * (start // thin)
            energy = head_energy + squares[at + len(head)] - squares[at]
            score = likeness(head, past[at:at + len(head)], energy)
            if score > best:
                best = score
                best_start = start
        return best_start

    def flush(self) -> bytes:
        """Hand out what was held back, at the end of the stream."""
        out = self.held + self.rest
        self.held = b""
        self.rest = b""
        self.sent += len(out)
        self.paid()
        return out


class Handler(BaseHTTPRequestHandler):
    """Answers one request: the page, the word ok, or an endless sound stream."""

    server_version = "retro-audio-web"
    sys_version = ""
    protocol_version = "HTTP/1.0"
    # A listener that neither sends its request nor takes data for this long is dropped.
    timeout = 60

    def log_message(self, format: str, *args: object) -> None:
        """Write a log line to standard error, with control characters made harmless."""
        line = re.sub(r"[\x00-\x1f\x7f-\x9f]", "?", format % args)
        sys.stderr.write("%s %s\n" % (self.address_string(), line))

    def head(self, code: int, content_type: str, length: Optional[int] = None) -> None:
        """Send the status line and the headers every answer carries."""
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", CSP)
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        if length is not None:
            self.send_header("Content-Length", str(length))
        self.end_headers()

    def text(self, code: int, message: str) -> None:
        """Answer with one line of plain text."""
        body = (message + "\n").encode()
        self.head(code, "text/plain; charset=utf-8", len(body))
        self.wfile.write(body)

    def do_GET(self) -> None:
        """Answer a GET request (http.server calls this by name)."""
        host = (self.headers.get("Host") or "").strip().lower()
        if "*" not in HOSTS and host not in HOSTS:
            self.text(421, "this page is not served under that name (see RETRO_HOSTS)")
            return
        path = self.path.split("?", 1)[0]
        if path == "/":
            self.head(200, "text/html; charset=utf-8", len(PAGE))
            self.wfile.write(PAGE)
        elif path == "/ok":
            self.text(200, "ok")
        elif path in ("/pcm", "/mp3"):
            self.listen(as_mp3=path == "/mp3")
        else:
            self.text(404, "not found")

    def listen(self, as_mp3: bool) -> None:
        """Give the listener a sound stream, if there is a free place (and lame, for MP3)."""
        if as_mp3 and not (os.path.isfile(LAME_BIN) and os.access(LAME_BIN, os.X_OK)):
            self.log_message("%s", "the lame program was not found: no MP3 stream")
            self.text(503, "the lame program is not installed on the server")
            return
        if not slots.acquire(blocking=False):
            self.text(503, "busy")
            return
        try:
            self.stream(as_mp3)
        finally:
            slots.release()

    def copy(self, source: int) -> None:
        """Send what arrives on the file descriptor to the listener until either side ends.

        Checks once a second that the listener is still there, so that a listener who leaves
        while the guest is silent does not keep a place for ever.
        """
        while True:
            if not select.select([source], [], [], 1.0)[0]:
                if gone(self.connection):
                    return
                continue
            data = os.read(source, 4096)
            if not data:
                return
            self.wfile.write(data)
            self.wfile.flush()

    def stream(self, as_mp3: bool) -> None:
        """Run the sound reader (and the encoder) and copy the result to the listener."""
        processes: List[subprocess.Popen[bytes]] = []
        try:
            reader = subprocess.Popen(
                RELAY,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                bufsize=0,
            )
            processes.append(reader)
            if as_mp3:
                encoder = subprocess.Popen(
                    LAME,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    bufsize=0,
                )
                processes.append(encoder)
                self.head(200, "audio/mpeg")
                threading.Thread(target=self.pump, args=(reader, encoder), daemon=True).start()
                self.copy(pipe_of(encoder.stdout).fileno())
            else:
                self.head(200, "application/octet-stream")
                self.copy(pipe_of(reader.stdout).fileno())
        except (BrokenPipeError, ConnectionResetError, socket.timeout):
            pass
        except OSError as error:
            self.log_message("stream ended: %s", error)
        finally:
            for process in processes:
                if process.poll() is None:
                    process.kill()
                process.wait()
                for pipe_end in (process.stdin, process.stdout):
                    try:
                        if pipe_end:
                            pipe_end.close()
                    except OSError:
                        pass

    def pump(self, reader: subprocess.Popen[bytes], encoder: subprocess.Popen[bytes]) -> None:
        """Feed the encoder.

        First a head start of silence, so that the player has a cushion before the live sound
        (which arrives exactly as fast as it plays). Then the guest's sound, with lost time paid
        back by the Pacer.
        """
        pacer = Pacer(lambda line: self.log_message("%s", line))
        heard = pipe_of(reader.stdout)
        to_encoder = pipe_of(encoder.stdin)
        try:
            # In pieces: the encoder's output is being read meanwhile.
            left = int(SAMPLE_RATE * PREFILL) * FRAME
            while left > 0:
                size = min(left, 65536)
                to_encoder.write(bytes(size))
                left -= size
            while True:
                chunk = os.read(heard.fileno(), 4096)
                if not chunk:
                    break
                out = pacer.feed(chunk, time.monotonic())
                if out:
                    to_encoder.write(out)
            out = pacer.flush()
            if out:
                to_encoder.write(out)
        except (OSError, ValueError):
            pass
        finally:
            try:
                to_encoder.close()
            except (OSError, ValueError):
                pass


def main() -> None:
    """Serve the page on the loopback address until stopped."""
    server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    server.daemon_threads = True
    server.serve_forever()


if __name__ == "__main__":
    main()
