#!/usr/bin/env python3
"""Sound of a QEMU guest as a small web page, for a phone that shows the picture in another app.

Listens on 127.0.0.1 only. Each listener gets its own run of qemu_vnc_audio.py (which asks QEMU's loopback
display for the audio only and can send no keys or mouse events). Nothing is read from the request except its path
and its Host header. The sound is passed on exactly as the guest plays it (no volume change).

  /       the page (two ways to play: low delay, or an ordinary audio stream that keeps playing in the background)
  /pcm    raw sound, signed 16-bit little-endian, stereo, 44100 Hz, endless
  /mp3    the same as an MP3 stream (needs the lame program)
  /ok     the word ok

Environment: RETRO_WEB_PORT (default 8610), RETRO_VNC_PORT (5910), RETRO_MAX (listeners, 3), RETRO_PREFILL (seconds of
silence at the start of the MP3 stream, 3), RETRO_LAME (path of lame; default: found on PATH), RETRO_RELAY (path of
qemu_vnc_audio.py; default: next to this file), RETRO_HOSTS (extra names, comma separated, that the page may be asked
for, for example the name a reverse proxy uses; "*" accepts any).
"""
import array, os, re, select, shutil, socket, subprocess, sys, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = int(os.environ.get("RETRO_WEB_PORT", "8610"))
MAX = int(os.environ.get("RETRO_MAX", "3"))
PREFILL = float(os.environ.get("RETRO_PREFILL", "3"))   # seconds of silence at the start of the MP3 stream
RELAY = [sys.executable, os.environ.get("RETRO_RELAY", os.path.join(os.path.dirname(os.path.abspath(__file__)), "qemu_vnc_audio.py")),
         "--port", os.environ.get("RETRO_VNC_PORT", "5910"), "--wait"]
LAME_BIN = os.environ.get("RETRO_LAME") or shutil.which("lame") or "/usr/bin/lame"
LAME = [LAME_BIN, "--quiet", "-r", "-s", "44.1", "--bitwidth", "16", "--signed", "--little-endian", "-m", "m", "-a",
        "--cbr", "-b", "96", "--nores", "-q", "7", "--flush", "-", "-"]
HOSTS = {h.strip().lower() for h in os.environ.get("RETRO_HOSTS", "").split(",") if h.strip()}
HOSTS |= {"127.0.0.1:%d" % PORT, "localhost:%d" % PORT, "[::1]:%d" % PORT}
CSP = ("default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; media-src 'self'; "
       "frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
RATE = 176400                 # bytes of sound per second
slots = threading.BoundedSemaphore(max(MAX, 1))

PAGE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Guest sound</title>
<style>
 body{font:17px/1.45 -apple-system,system-ui,sans-serif;margin:0;padding:22px;background:#008080;color:#fff}
 main{max-width:30em;margin:auto;background:#c0c0c0;color:#000;border:2px solid;border-color:#fff #404040 #404040 #fff;padding:0 0 14px}
 h1{font-size:17px;margin:0 0 12px;padding:6px 10px;background:#000080;color:#fff}
 p,div.row{margin:10px 14px}
 button{font:inherit;padding:10px 14px;margin:4px 6px 4px 0;background:#c0c0c0;color:#000;border:2px solid;border-color:#fff #404040 #404040 #fff;min-width:9em}
 button:active{border-color:#404040 #fff #fff #404040}
 #state{font-weight:600} small{color:#333}
</style></head><body><main>
<h1>Guest sound</h1>
<p id="state">Stopped.</p>
<div class="row"><button id="low">Play, low delay</button><button id="bg">Play, background</button><button id="stop">Stop</button></div>
<p><small><b>Low delay</b> is closest to the picture but may go silent when this page is not in front.
<b>Background</b> keeps playing behind other apps but runs a few seconds late. Start one, then switch to your viewer app.</small></p>
<p><small id="info"></small></p>
<audio id="a" preload="none"></audio>
</main><script>
"use strict";
const $=id=>document.getElementById(id), state=$("state"), info=$("info"), el=$("a");
let ctx=null, abort=null, timer=null;
function quiet(){ if(abort){abort.abort();abort=null} if(ctx){ctx.close();ctx=null} if(timer){clearInterval(timer);timer=null} }
function stop(){ quiet(); el.pause(); el.removeAttribute("src"); el.load(); state.textContent="Stopped."; info.textContent=""; }
async function low(){
  stop(); const AC=window.AudioContext||window.webkitAudioContext; ctx=new AC({sampleRate:44100,latencyHint:"interactive"});
  await ctx.resume(); abort=new AbortController(); state.textContent="Connecting...";
  const TARGET=0.12, MAXAHEAD=0.6; let next=0, rest=new Uint8Array(0), dropped=0, got=0;
  timer=setInterval(()=>{ if(!ctx)return; const ahead=Math.max(0,next-ctx.currentTime), out=(ctx.outputLatency||ctx.baseLatency||0);
    info.textContent="Buffered "+Math.round(ahead*1000)+" ms + output "+Math.round(out*1000)+" ms; skipped "+dropped+" pieces to stay close."; },500);
  try{
    const r=await fetch("pcm",{signal:abort.signal,cache:"no-store"}); if(!r.ok) throw new Error("server said "+r.status);
    const rd=r.body.getReader(); state.textContent="Playing (low delay). Silence is normal while the guest makes no sound.";
    for(;;){ const {done,value}=await rd.read(); if(done) break;
      let buf=new Uint8Array(rest.length+value.length); buf.set(rest); buf.set(value,rest.length);
      const frames=buf.length>>2; rest=buf.slice(frames*4); if(!frames) continue; got+=frames;
      const now=ctx.currentTime; if(next<now+0.02) next=now+TARGET;
      if(next-now>MAXAHEAD){ dropped++; continue; }
      const ab=ctx.createBuffer(2,frames,44100), l=ab.getChannelData(0), rr=ab.getChannelData(1), dv=new DataView(buf.buffer,0,frames*4);
      for(let i=0;i<frames;i++){ l[i]=dv.getInt16(i*4,true)/32768; rr[i]=dv.getInt16(i*4+2,true)/32768; }
      const s=ctx.createBufferSource(); s.buffer=ab; s.connect(ctx.destination); s.start(next); next+=frames/44100; }
    quiet(); info.textContent=""; state.textContent="The sound stream ended. Press play to reconnect.";
  }catch(e){ if(e.name!=="AbortError"){ quiet(); info.textContent=""; state.textContent="Stopped: "+e.message; } }
}
function bg(){ stop(); el.src="mp3?"+Date.now(); state.textContent="Connecting...";
  el.play().then(()=>{state.textContent="Playing (background stream). Expect it a few seconds behind the picture.";})
           .catch(e=>{state.textContent="Could not start (is the lame program installed on the server?): "+e.message;}); }
$("low").onclick=low; $("bg").onclick=bg; $("stop").onclick=stop;
el.onended=()=>{state.textContent="The sound stream ended. Press play to reconnect.";};
</script></body></html>
""".encode()


def gone(conn):
    """True when the listener has closed its side (it sends nothing after the request, so readable means closed)."""
    try:
        if not select.select([conn], [], [], 0)[0]: return False
        return conn.recv(1, socket.MSG_PEEK | socket.MSG_DONTWAIT) == b""
    except (BlockingIOError, InterruptedError):
        return False
    except OSError:
        return True


def peak(buf):
    a = array.array("h"); a.frombytes(buf[:len(buf) & ~1])
    if sys.byteorder != "little": a.byteswap()
    return max(max(a), -min(a)) if a else 0


def fade(buf, up):
    """Fade a piece of 16-bit stereo sound in (up) or out."""
    a = array.array("h"); a.frombytes(buf[:len(buf) & ~3])
    if sys.byteorder != "little": a.byteswap()
    n = len(a) // 2
    for i in range(n):
        k = (i if up else n - 1 - i) / n
        a[2 * i] = int(a[2 * i] * k); a[2 * i + 1] = int(a[2 * i + 1] * k)
    if sys.byteorder != "little": a.byteswap()
    return a.tobytes()


class Pacer:
    """Decides when lost time is paid back with silence. Measured: while the guest loads, its sound stops for 0.2 to 1 s
    and then goes on where it stopped (nothing is lost, it is late for good): about 1.6 s in a minute of play. Sent as it
    comes, that empties the player's cushion; filled at once, it cuts a hole into speech. So the missing time is paid back
    only while nothing loud is playing (background level), faded out and in, at most FILL_MAX seconds at a time, and speech
    is left whole unless more than FORCE seconds are missing. After RESTART seconds without sound (the guest was silent or
    stopped: QEMU sends nothing then) nothing is filled: the clock starts again.

    feed(chunk, now) returns the bytes to send on. One chunk is always held back so that a fade-out can be applied to it."""
    QUIET = 3000; FORCE = 2.0; FILL_MAX = 1.0; RESTART = 5.0

    def __init__(self, log=None):
        self.sent = 0; self.t0 = None; self.held = b""; self.quiet_run = 0; self.log = log

    def feed(self, b, now):
        if self.t0 is None: self.t0 = now - len(b) / RATE
        behind = (now - self.t0) * RATE - self.sent - len(self.held)
        if behind > RATE * self.RESTART:                  # a long silence, not a stall: do not fill it, start the clock again
            self.t0 = now - (self.sent + len(self.held) + len(b)) / RATE
            behind = 0
        self.quiet_run = self.quiet_run + 1 if peak(b) < self.QUIET else 0
        out = b""
        if self.held and len(self.held) % 4 == 0 and len(b) % 4 == 0 and (
                behind > RATE * self.FORCE or (behind > RATE * 0.25 and self.quiet_run >= 12)):
            pad = int(min(behind - RATE * 0.05, RATE * self.FILL_MAX)) & ~3
            if self.log: self.log("filled %d ms (level %d)" % (pad * 1000 // RATE, peak(b)))
            out = fade(self.held, False) + bytes(pad)
            self.held = fade(b, True); self.quiet_run = 0
        else:
            out = self.held; self.held = b
        self.sent += len(out)
        return out

    def flush(self):
        out, self.held = self.held, b""
        self.sent += len(out)
        return out


class H(BaseHTTPRequestHandler):
    server_version = "retro-audio-web"; sys_version = ""; protocol_version = "HTTP/1.0"
    timeout = 60                  # a listener that neither sends its request nor takes data for this long is dropped

    def log_message(self, fmt, *args):
        line = re.sub(r"[\x00-\x1f\x7f-\x9f]", "?", fmt % args)
        sys.stderr.write("%s %s\n" % (self.address_string(), line))

    def head(self, code, ctype, length=None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", CSP)
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        if length is not None: self.send_header("Content-Length", str(length))
        self.end_headers()

    def text(self, code, msg):
        body = (msg + "\n").encode()
        self.head(code, "text/plain; charset=utf-8", len(body)); self.wfile.write(body)

    def do_GET(self):
        host = (self.headers.get("Host") or "").strip().lower()
        if "*" not in HOSTS and host not in HOSTS:
            return self.text(421, "this page is not served under that name (see RETRO_HOSTS)")
        path = self.path.split("?", 1)[0]
        if path == "/":
            self.head(200, "text/html; charset=utf-8", len(PAGE)); self.wfile.write(PAGE)
        elif path == "/ok":
            self.text(200, "ok")
        elif path in ("/pcm", "/mp3"):
            if path == "/mp3" and not (os.path.isfile(LAME_BIN) and os.access(LAME_BIN, os.X_OK)):
                self.log_message("%s", "the lame program was not found: no MP3 stream")
                return self.text(503, "the lame program is not installed on the server")
            if not slots.acquire(blocking=False):
                return self.text(503, "busy")
            try: self.stream(path == "/mp3")
            finally: slots.release()
        else:
            self.text(404, "not found")

    def copy(self, fd):
        """Send what arrives on fd to the listener until either side ends. Checks once a second that the listener is
        still there, so a listener who leaves while the guest is silent does not keep a place for ever."""
        while True:
            if not select.select([fd], [], [], 1.0)[0]:
                if gone(self.connection): return
                continue
            b = os.read(fd, 4096)
            if not b: return
            self.wfile.write(b); self.wfile.flush()

    def stream(self, mp3):
        procs = []
        try:
            relay = subprocess.Popen(RELAY, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, bufsize=0)
            procs.append(relay)
            if mp3:
                enc = subprocess.Popen(LAME, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0)
                procs.append(enc)
                self.head(200, "audio/mpeg")
                threading.Thread(target=self.pump, args=(relay, enc), daemon=True).start()
                self.copy(enc.stdout.fileno())
            else:
                self.head(200, "application/octet-stream")
                self.copy(relay.stdout.fileno())
        except (BrokenPipeError, ConnectionResetError, socket.timeout):
            pass
        except OSError as e:
            self.log_message("stream ended: %s", e)
        finally:
            for p in procs:
                if p.poll() is None: p.kill()
                p.wait()
                for f in (p.stdin, p.stdout):
                    try:
                        if f: f.close()
                    except OSError: pass

    def pump(self, relay, enc):
        """Feed the encoder: first a head start of silence, so the player has a cushion before the live sound (which
        arrives exactly as fast as it plays), then the guest's sound with lost time paid back by the Pacer."""
        pacer = Pacer(lambda m: self.log_message("%s", m))
        try:
            left = int(44100 * PREFILL) * 4
            while left > 0:                               # in pieces: the encoder's output is being read meanwhile
                n = min(left, 65536); enc.stdin.write(bytes(n)); left -= n
            while True:
                b = os.read(relay.stdout.fileno(), 4096)
                if not b: break
                out = pacer.feed(b, time.monotonic())
                if out: enc.stdin.write(out)
            out = pacer.flush()
            if out: enc.stdin.write(out)
        except (OSError, ValueError):
            pass
        finally:
            try: enc.stdin.close()
            except (OSError, ValueError): pass


if __name__ == "__main__":
    srv = ThreadingHTTPServer(("127.0.0.1", PORT), H)
    srv.daemon_threads = True
    srv.serve_forever()
