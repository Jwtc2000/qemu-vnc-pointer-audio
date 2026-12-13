#!/usr/bin/env python3
"""Sound of a QEMU guest as a small web page, for a phone that shows the picture in another app.

Listens on 127.0.0.1 only. Each listener gets its own run of qemu_vnc_audio.py (which asks QEMU's loopback
display for the audio only and can send no keys or mouse events). Nothing is read from the request except its path.

  /       the page (two ways to play: low delay, or an ordinary audio stream that keeps playing in the background)
  /pcm    raw sound, signed 16-bit little-endian, stereo, 44100 Hz, endless
  /mp3    the same as an MP3 stream (needs the lame program)
  /ok     the word ok

Environment: RETRO_WEB_PORT (default 8610), RETRO_GAIN (default 1 = untouched; above 1 quiet passages are made louder, which changes the level audibly), RETRO_MAX (listeners, default 3).
"""
import array, os, subprocess, sys, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = int(os.environ.get("RETRO_WEB_PORT", "8610"))
GAIN = int(os.environ.get("RETRO_GAIN", "1"))
MAX = int(os.environ.get("RETRO_MAX", "3"))
PREFILL = float(os.environ.get("RETRO_PREFILL", "3"))   # seconds of silence at the start of the MP3 stream
RELAY = [sys.executable, os.environ.get("RETRO_RELAY", os.path.join(os.path.dirname(os.path.abspath(__file__)), "qemu_vnc_audio.py")),
         "--port", os.environ.get("RETRO_VNC_PORT", "5910"), "--wait"]
LAME = ["/usr/bin/lame", "--quiet", "-r", "-s", "44.1", "--bitwidth", "16", "--signed", "--little-endian", "-m", "m", "-a",
        "--cbr", "-b", "96", "--nores", "-q", "7", "--flush", "-", "-"]
slots = threading.BoundedSemaphore(MAX)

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
function stop(){ if(abort){abort.abort();abort=null} if(ctx){ctx.close();ctx=null} if(timer){clearInterval(timer);timer=null}
  el.pause(); el.removeAttribute("src"); el.load(); state.textContent="Stopped."; info.textContent=""; }
async function low(){
  stop(); const AC=window.AudioContext||window.webkitAudioContext; ctx=new AC({sampleRate:44100,latencyHint:"interactive"});
  await ctx.resume(); abort=new AbortController(); state.textContent="Connecting...";
  const TARGET=0.12, MAXAHEAD=0.6; let next=0, rest=new Uint8Array(0), dropped=0, got=0;
  timer=setInterval(()=>{ if(!ctx)return; const ahead=Math.max(0,next-ctx.currentTime), out=(ctx.outputLatency||ctx.baseLatency||0);
    info.textContent="Buffered "+Math.round(ahead*1000)+" ms + output "+Math.round(out*1000)+" ms; skipped "+dropped+" pieces to stay close."; },500);
  try{
    const r=await fetch("pcm",{signal:abort.signal,cache:"no-store"}); if(!r.ok) throw new Error("server said "+r.status);
    const rd=r.body.getReader(); state.textContent="Playing (low delay). Silence is normal while Windows makes no sound.";
    for(;;){ const {done,value}=await rd.read(); if(done) break;
      let buf=new Uint8Array(rest.length+value.length); buf.set(rest); buf.set(value,rest.length);
      const frames=buf.length>>2; rest=buf.slice(frames*4); if(!frames) continue; got+=frames;
      const now=ctx.currentTime; if(next<now+0.02) next=now+TARGET;
      if(next-now>MAXAHEAD){ dropped++; continue; }
      const ab=ctx.createBuffer(2,frames,44100), l=ab.getChannelData(0), rr=ab.getChannelData(1), dv=new DataView(buf.buffer,0,frames*4);
      for(let i=0;i<frames;i++){ l[i]=dv.getInt16(i*4,true)/32768; rr[i]=dv.getInt16(i*4+2,true)/32768; }
      const s=ctx.createBufferSource(); s.buffer=ab; s.connect(ctx.destination); s.start(next); next+=frames/44100; }
    state.textContent="The sound stream ended. Press play to reconnect.";
  }catch(e){ if(e.name!=="AbortError") state.textContent="Stopped: "+e.message; }
}
function bg(){ stop(); el.src="mp3?"+Date.now(); state.textContent="Connecting...";
  el.play().then(()=>{state.textContent="Playing (background stream). Expect it a few seconds behind the picture.";})
           .catch(e=>{state.textContent="Could not start: "+e.message;}); }
$("low").onclick=low; $("bg").onclick=bg; $("stop").onclick=stop;
el.onended=()=>{state.textContent="The sound stream ended. Press play to reconnect.";};
</script></body></html>
""".encode()


class Louder:
    """Make quiet sound louder without ever clipping: up to GAIN times, turned down at once when the sound gets loud and
    back up slowly (about 4 s) when it is quiet again. One per listener."""
    CEIL = 28000

    def __init__(self):
        self.g = float(GAIN); self.carry = b""

    def __call__(self, chunk):
        if GAIN == 1: return chunk          # the default: the game's own mix, untouched
        data = self.carry + chunk
        n = len(data) & ~1
        self.carry = data[n:]
        a = array.array("h"); a.frombytes(data[:n])
        if not a: return b""
        if sys.byteorder != "little": a.byteswap()
        peak = max(max(a), -min(a), 1)
        self.g = min(float(GAIN), self.CEIL / peak, self.g * 1.01)
        g = self.g
        if g != 1.0: a = array.array("h", [int(v * g) for v in a])
        if sys.byteorder != "little": a.byteswap()
        return a.tobytes()


class H(BaseHTTPRequestHandler):
    server_version = "retro-audio-web"; sys_version = ""; protocol_version = "HTTP/1.0"

    def log_message(self, fmt, *args):
        sys.stderr.write("%s %s\n" % (self.address_string(), fmt % args))

    def head(self, code, ctype, length=None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        if length is not None: self.send_header("Content-Length", str(length))
        self.end_headers()

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path == "/":
            self.head(200, "text/html; charset=utf-8", len(PAGE)); self.wfile.write(PAGE)
        elif path == "/ok":
            self.head(200, "text/plain", 3); self.wfile.write(b"ok\n")
        elif path in ("/pcm", "/mp3"):
            if not slots.acquire(blocking=False):
                self.head(503, "text/plain", 5); self.wfile.write(b"busy\n"); return
            try: self.stream(path == "/mp3")
            finally: slots.release()
        else:
            self.head(404, "text/plain", 10); self.wfile.write(b"not found\n")

    def stream(self, mp3):
        relay = subprocess.Popen(RELAY, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, bufsize=0)
        enc = None
        try:
            if mp3:
                enc = subprocess.Popen(LAME, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0)
                # a head start of silence, sent at once, so the player has a cushion before the live sound (which arrives
                # exactly as fast as it plays) follows
                enc.stdin.write(bytes(int(44100 * PREFILL) * 4))
                threading.Thread(target=self.pump, args=(relay, enc), daemon=True).start()
                self.head(200, "audio/mpeg")
                while True:
                    b = os.read(enc.stdout.fileno(), 4096)
                    if not b: break
                    self.wfile.write(b); self.wfile.flush()
            else:
                self.head(200, "application/octet-stream")
                louder = Louder()
                while True:
                    b = os.read(relay.stdout.fileno(), 4096)
                    if not b: break
                    self.wfile.write(louder(b)); self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            for p in (relay, enc):
                if p and p.poll() is None:
                    p.kill()
                if p: p.wait()

    @staticmethod
    def pump(relay, enc):
        """Feed the encoder. Measured: while the VM loads the next screen its sound stops for 0.2 to 1 s and then
        goes on where it stopped (nothing is lost, it is late for good): about 1.6 s in a minute of play. Sent as it comes,
        that empties the player's cushion; filled at once, it cuts a hole into speech. So the missing time is paid back
        with silence only while nothing loud is playing (background music level), faded out and in, and speech is left whole.
        Only when more than FORCE seconds are missing is it filled regardless."""
        import time
        RATE = 176400; QUIET = 3000; FORCE = 2.0
        louder = Louder(); sent = 0; t0 = None; held = b""; quiet_run = 0

        def peak(buf):
            a = array.array("h"); a.frombytes(buf[:len(buf) & ~1])
            if sys.byteorder != "little": a.byteswap()
            return max(max(a), -min(a)) if a else 0

        def fade(buf, up):
            a = array.array("h"); a.frombytes(buf[:len(buf) & ~3])
            if sys.byteorder != "little": a.byteswap()
            n = len(a) // 2
            for i in range(n):
                k = (i if up else n - 1 - i) / n
                a[2 * i] = int(a[2 * i] * k); a[2 * i + 1] = int(a[2 * i + 1] * k)
            if sys.byteorder != "little": a.byteswap()
            return a.tobytes()

        try:
            while True:
                b = os.read(relay.stdout.fileno(), 4096)
                if not b: break
                b = louder(b)
                now = time.monotonic()
                if t0 is None: t0 = now - len(b) / RATE
                behind = (now - t0) * RATE - sent - len(held)
                quiet_run = quiet_run + 1 if peak(b) < QUIET else 0
                if held and len(held) % 4 == 0 and len(b) % 4 == 0 and (
                        behind > RATE * FORCE or (behind > RATE * 0.25 and quiet_run >= 12)):
                    pad = int(behind - RATE * 0.05) & ~3
                    sys.stderr.write("filled %d ms (level %d)\n" % (pad * 1000 // RATE, peak(b)))
                    enc.stdin.write(fade(held, False) + bytes(pad)); sent += len(held) + pad
                    held = fade(b, True); quiet_run = 0
                    continue
                if held: enc.stdin.write(held); sent += len(held)
                held = b
        except OSError:
            pass
        finally:
            try: enc.stdin.close()
            except OSError: pass


if __name__ == "__main__":
    srv = ThreadingHTTPServer(("127.0.0.1", PORT), H)
    srv.daemon_threads = True
    srv.serve_forever()
