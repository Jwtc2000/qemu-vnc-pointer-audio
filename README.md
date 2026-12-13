<p align="center">
  <img src="assets/banner.svg" alt="qemu-vnc-pointer-audio: two fixes for old guests in QEMU over VNC" width="100%">
</p>

<p align="center">
  <img alt="Python 3" src="https://img.shields.io/badge/python-3-FFD83D?labelColor=111111">
  <img alt="Python packages needed: none" src="https://img.shields.io/badge/python%20packages-none-00B3A4?labelColor=111111">
  <img alt="Tested on: Windows 95" src="https://img.shields.io/badge/tested%20on-Windows%2095-FF4FA3?labelColor=111111">
  <img alt="Licence: MIT" src="https://img.shields.io/badge/licence-MIT-7A3FF2?labelColor=111111">
</p>

<p align="center">
  <a href="#do-you-need-this">Do you need this?</a> ·
  <a href="#quick-start">Quick start</a> ·
  <a href="#why-the-pointers-drift">Why the pointers drift</a> ·
  <a href="#sound">Sound</a> ·
  <a href="#troubleshooting">Troubleshooting</a> ·
  <a href="#safety">Safety</a> ·
  <a href="#how-this-was-built">How this was built</a>
</p>

# qemu-vnc-pointer-audio: two fixes for old guests in QEMU over VNC

- **Fix 1: the pointer.** The VNC cursor and the guest's cursor drift apart, and taps land in the wrong place.
- **Fix 2: the sound.** Your VNC viewer plays no sound from the guest.

Both are for old guest systems (Windows 95, Windows 3.1, DOS, NT 4) run in QEMU or Proxmox and used through a VNC viewer,
above all from a phone or tablet. So far they have been tested with Windows 95 only (see Tested with). The two fixes are
independent: use either one alone, or both together.

| Problem you see | Fix | Script |
|---|---|---|
| Two pointers that do not line up; clicks and taps land short | Pointer relay | `vnc_pointer_relay.py` |
| No sound in the viewer, or you want the sound on a phone while a viewer app shows the picture | Sound reader and sound page | `qemu_vnc_audio.py`, `audio_web.py` |

Three small Python scripts, standard library only (the MP3 stream also needs the `lame` program). Everything listens on the loopback address only.

| Script | What it does |
|---|---|
| `vnc_pointer_relay.py` | Sits between the viewer and QEMU's VNC display and re-sends pointer moves in small, paced steps, so every move arrives and the two pointers stay together |
| `qemu_vnc_audio.py` | Reads only the sound from a QEMU VNC display (QEMU's audio extension) and writes raw audio to standard output |
| `audio_web.py` | Serves that sound as a web page: a low-delay player, and an MP3 stream that keeps playing while another app is in front |

## How it fits together

Both fixes in use, with the default ports:

```mermaid
flowchart LR
    accTitle: Both fixes in use, with the default ports
    accDescr: The VNC viewer connects to the pointer relay on TCP port 5910, and the relay connects to the VNC display of QEMU on TCP port 5911. The web browser connects to audio_web.py over HTTP on TCP port 8610. For each listener that is playing, audio_web.py starts qemu_vnc_audio.py, which connects to port 5910 like a viewer and asks for the sound only. For the MP3 stream audio_web.py also starts the lame encoder. Everything on the machine that runs QEMU listens on 127.0.0.1 only.
    V["VNC viewer<br/>picture, pointer, keys"]
    B["Web browser<br/>sound player"]
    subgraph host["Machine that runs QEMU: every listener is on 127.0.0.1"]
        R["vnc_pointer_relay.py<br/>paces pointer moves"]
        W["audio_web.py<br/>sound page"]
        A["qemu_vnc_audio.py<br/>sound reader"]
        L["lame<br/>MP3 encoder"]
        subgraph qemu["QEMU"]
            Q["VNC display :11<br/>with audiodev="]
            G["Guest system<br/>emulated PS/2 mouse and sound card"]
        end
    end
    V -- "VNC, TCP 5910" --> R
    R -- "VNC, TCP 5911" --> Q
    B -- "HTTP, TCP 8610" --> W
    W -. "starts, reads its output" .-> A
    W -. "starts, for the MP3 stream" .-> L
    A -- "VNC, TCP 5910, sound only" --> R
    Q -- "mouse moves in, sound out" --- G
```

| In the diagram | Means |
|---|---|
| Solid arrow | A TCP connection, opened by the side the arrow starts from. The answer (picture, sound) comes back over the same connection |
| Dotted arrow | `audio_web.py` starts that program, once for each listener that is playing, and exchanges the sound with it through pipes |
| Plain line | Inside QEMU: the display passes pointer moves to the emulated mouse and receives what the emulated sound card plays |

- **From another device,** the two connections on the left go through an SSH tunnel or an HTTPS proxy you trust (see Quick
  start and Safety); nothing here listens on a network address.
- **Pointer fix alone:** only the viewer, the relay and QEMU.
- **Sound fix alone:** no relay. QEMU's display is `:10`, so QEMU itself listens on 5910 and the sound reader connects to it.
- A sound reader counts as one of the relay's viewers (`SMOOTH_MAX`). It never sends pointer or key messages.

## Do you need this?

- **Pointer:** only if the guest uses QEMU's PS/2 mouse. A guest with a working driver for an absolute pointing device
  has no drift at all: Windows 2000 and later have one for QEMU's USB tablet (`-device usb-tablet`), and Windows 98 often
  does (not tested here). Windows 95, Windows 3.1, DOS and NT 4 ship no such driver. Third-party absolute-pointer drivers
  exist for some of them; if one works for your guest, use it. This relay is for when none does, or when you would rather
  not install anything in the guest.
- **Sound:** only if your viewer does not play QEMU's VNC audio. Most do not; phone and tablet viewers in particular.

## You need

- Python 3 on the machine that runs QEMU (written and tested on 3.13). Nothing to install: keep the three scripts in one folder.
- QEMU with the `audiodev=` option on `-vnc` (added in 2019, around QEMU 4.2; the exact release was not checked. Tested
  on QEMU 11 only).
- For the Background button of the sound page: the `lame` program (`apt install lame` or your system's equivalent).
- `sox` only if you want to try the command-line example under Sound.

## Quick start

Step 1 is for both fixes. Steps 2 and 5 are the pointer fix, step 4 is the sound fix, and step 3 connects your viewer either
way. For the sound fix alone, skip steps 2 and 5 and use display `:10` in step 1, so that QEMU itself listens on 5910.
Each script keeps running in its own terminal (or as a service, see below).

1. **QEMU:** give the guest a second VNC display on the loopback address, with the sound device attached to it.

       -audiodev none,id=snd -device sb16,audiodev=snd -vnc 127.0.0.1:11,audiodev=snd

   (If you already have an `-audiodev`, use its id instead of adding one. Any emulated sound card works, not only `sb16`.)

2. **Pointer relay:** viewers connect to port 5910, the relay passes them on to 5911.

       python3 vnc_pointer_relay.py

3. **Viewer:** connect to `127.0.0.1:5910`, no VNC password. From another device, go through an SSH tunnel:

       ssh -L 5910:127.0.0.1:5910 you@your-qemu-host

4. **Sound page** (needs the `lame` program for the MP3 stream):

       python3 audio_web.py          # then open http://127.0.0.1:8610/

   From a phone or another computer the page needs a way in as well: add `-L 8610:127.0.0.1:8610` to the tunnel in step 3,
   or put an HTTPS reverse proxy you trust in front of it (see Safety). The page only answers under the names
   `127.0.0.1:8610` and `localhost:8610`; when a proxy asks for it under another name, list that name in `RETRO_HOSTS`.

5. **In the guest:** set the pointer speed to its slowest setting, so the guest adds no acceleration of its own.

### On Proxmox VE

The same QEMU options go into the VM's `args`:

    qm set <vmid> --args '-audiodev none,id=snd -device sb16,audiodev=snd -vnc 127.0.0.1:11,audiodev=snd'

Stop and start the VM afterwards (a reboot inside the guest is not enough). Proxmox VE hands out ports 5900 to 5999 for
its own console sessions, so on a busy host pick other numbers (any free display number and ports work; set
`SMOOTH_LISTEN`, `SMOOTH_TARGET` and `RETRO_VNC_PORT` to match). A viewer that connects straight to QEMU, such as a
built-in web console, is not helped by the relay.

## Why the pointers drift

A guest without a tablet driver gets QEMU's relative PS/2 mouse. QEMU turns each pointer position from the viewer into
"moved by dx, dy". Measured on QEMU 11 in software emulation (TCG) with a Windows 95 guest (640x480):

- One move took effect for at most 127 pixels per axis. A jump of +463, -293 moved the guest pointer +127, -127.
- A move that followed another with no pause was lost. Steps of 60 pixels sent 5 ms apart mostly arrived, with one lost
  now and then. Steps of up to 110 pixels sent 35 ms apart all arrived. The numbers are under Measurements below.

What was measured is the effect, not where the movement is lost. QEMU's PS/2 mouse code
([`hw/input/ps2.c`](https://gitlab.com/qemu-project/qemu/-/blob/master/hw/input/ps2.c), current source, read but not
traced on the running guest) limits one mouse packet to 127 per axis, keeps the rest and sends it in further packets
straight away. So QEMU does not throw the rest of a large move away; on this guest only the first packet of such a run
took effect. Whether the rest is lost in the emulated keyboard controller or in the guest's mouse driver was not
determined. Both observations above fit that one explanation, which has not been tested either.

A tap on a touch screen is one large jump, so it shows the problem every time. Keep the guest's own pointer acceleration
off as well (Quick start, step 5): the relay assumes one pixel of movement sent is one pixel moved.

`vnc_pointer_relay.py` passes the VNC connection through untouched except for pointer messages, which it re-sends as
steps of at most 110 pixels, 35 ms apart. Moves that arrive faster are merged; a button press or release is never merged
and always happens at its own place, and key presses keep their order around it. When a viewer first moves the pointer,
the relay pushes the guest pointer into the top left corner once, so both sides start from the same place.

### Measurements

`tools/measure_pointer.py` sends a fixed list of 30 pointer moves (6 of at most 127 pixels, 24 longer, spread over the
screen) and reads the picture back over the same VNC connection to find where the guest's arrow really is. In this plain
mode it presses no button and no key. All readings are in `measurements/`, one line per move.

Windows 95 at 640x480, QEMU 11 in software emulation, pointer speed at its slowest, one run of each line:

| How the moves were sent | On target | Mean error | Largest error |
|---|---|---|---|
| Straight to QEMU, one VNC event per move (no relay) | 6 of 30 | 157 px | 340 px |
| Through `vnc_pointer_relay.py` (110 px, 35 ms) | 30 of 30 | 0 | 0 |

Without the relay the 6 moves that landed were the 6 short ones. In all 24 longer moves each axis moved exactly as far
as asked up to 127 pixels and no further (asked -439, +102: moved -127, +102).

**Taps and drags.** With `--mode tap` and `--mode drag` the script presses the left button inside a paint program in
the guest and reads the pencil marks back, which shows where the button really went down and came up. A tap is sent the
way a touch viewer sends it: one event with the button down at the target, away from where the pointer was, then one
with it up. 30 of each on the same guest, with their own list of 30 start and target points inside the paint program's
canvas (7 of them at most 127 pixels apart):

| | Straight to QEMU | Through the relay |
|---|---|---|
| Taps that left a dot at the target | 0 of 30 | 30 of 30 |
| Drags that began and ended where asked (within 1 px) | 7 of 30 | 29 of 30 |

Without the relay every tap drew a line instead of a dot: the guest took the button as down from where the pointer was
and dragged towards the target, stopping after 127 pixels. Even a tap 24 pixels away became a 24-pixel drag. So a tap
without the relay is not only misplaced, it is a short drag from the wrong place. Drags began in the right place and
ended up to 301 pixels short. Through the relay the one drag that missed ended 2 pixels short of its target, which may
be the paint program not drawing the last pixels of the stroke: that reading cannot tell the two apart.

**Step and gap.** The 30 plain moves of the first table again, this time split into steps by the script itself and sent
straight to QEMU, to see where it stops working (moves on target out of 30):

| Step | no gap | 5 ms | 15 ms | 35 ms |
|---|---|---|---|---|
| 60 px | 1 | 20 | 29 | 30 |
| 110 px | 5 | 27 | 30 | 30 |
| 127 px | 6 | 29 | 30 | 30 |

What this shows, and what it does not:

- The gap matters more than the step size. With no gap only the first step arrived, in every one of the 78 moves that
  needed more than one step; at 35 ms everything did, at every step size. The relay's 35 ms is about twice the shortest gap at which nothing was lost here (15 ms, for
  the two larger steps).
- Smaller steps are not safer: a move needs more of them, and each one is another chance to lose one. Every error in
  these runs equals one or more whole steps of that move going missing.
- Each cell is one run of 30 moves on one guest on one machine. A cell that says 30 means no loss was seen in 30 moves,
  not that none can happen. On a faster or slower machine the gap that works may differ: run the script and see.

```sh
python3 tools/measure_pointer.py --port 5911                          # straight to QEMU
python3 tools/measure_pointer.py --port 5910                          # through the relay
python3 tools/measure_pointer.py --port 5911 --step 110 --gap 0.015   # try another step and gap
python3 tools/measure_pointer.py --port 5910 --mode tap  --area 90,70,590,330    # presses the button: see below
python3 tools/measure_pointer.py --port 5910 --mode drag --area 90,70,590,330
```

The plain mode needs a guest that shows the standard arrow pointer, and nobody else using the guest meanwhile. A move it
cannot read with certainty is reported as unread and left out (none in the runs above).

The tap and drag modes press the left button, so read the notes at the top of the script first. They need a paint
program open in front in the guest (Paint on Windows 95: pencil tool, black on white), `--area` set to a rectangle of
the screen well inside its white canvas, and the canvas cleared between runs. Every press happens inside that rectangle.

### The relay's settings

Settings (environment): `SMOOTH_LISTEN` (5910), `SMOOTH_TARGET` (5911), `SMOOTH_STEP` (pixels, 110, at most 127),
`SMOOTH_GAP` (seconds, 0.035), `SMOOTH_MAX` (viewers at once, 8). The relay understands the standard client messages,
the common extensions (desktop size, continuous updates, fence) and QEMU's own (extended key events, audio). On anything
else it stops interpreting, passes the rest of that connection through unchanged and says so on standard error.

## Sound

    python3 qemu_vnc_audio.py --port 5910 --stats 10      # what is heard in 10 seconds
    python3 qemu_vnc_audio.py --port 5910 | play -t raw -r 44100 -e signed -b 16 -c 2 -      # play it with sox

The page from `audio_web.py` has two buttons:

- **Low delay** plays raw audio through the browser's Web Audio interface. The page aims to play 0.12 s behind what it
  receives. Phone browsers tend to silence it when the page is not in front.
- **Background** is an ordinary MP3 stream that keeps playing behind other apps. It starts with a 3 s cushion of silence,
  so it is at least 3 s behind. On a phone: start it, then switch to the viewer app.

Those delays are the page's own settings. Measured on the machine that runs QEMU, the page added under 10 ms to the raw
stream and 2.98 s to the MP3 stream. The delay at the listener's ear (network, browser, the device's audio) was not measured.

Settings (environment): `RETRO_WEB_PORT` (8610), `RETRO_VNC_PORT` (5910), `RETRO_PREFILL` (seconds of cushion, 3),
`RETRO_MAX` (listeners, 3), `RETRO_HOSTS` (extra names the page answers under, comma separated), `RETRO_LAME` and
`RETRO_RELAY` (paths of `lame` and `qemu_vnc_audio.py`, if not found by themselves). The sound is passed on exactly as
the guest plays it; there is no volume setting on purpose (see `CHANGELOG.md`).

## Troubleshooting

| What you see | What to do |
|---|---|
| Pointer still off by a little after every move | Guest pointer speed is not at its slowest setting, or the viewer connects to QEMU directly instead of to the relay |
| Pointer lands short now and then | Steps are still being lost, for example on a busy or slower machine: raise `SMOOTH_GAP` (try 0.05). A smaller `SMOOTH_STEP` did not help in the measurements here |
| Pointer goes to the top left corner when you connect | Intended, once per connection: that is how the relay learns where the guest pointer is |
| `qemu_vnc_audio.py --stats` hears nothing | QEMU sends no audio while the guest plays nothing. Play a sound in the guest first. Then check that the `-vnc` option carries `audiodev=` |
| The music is very quiet | Old games mix quiet music under full-volume speech. Turn the device volume up; boosting it in the stream clips or pumps, which is why there is no setting for it |
| Sound stops when the phone switches apps | Use the **Background** button, not **Low delay** |
| Sound is seconds behind the picture | Expected in Background mode (the cushion). Low delay mode is close to the picture but needs the page in front |
| Short silences in the music | The guest pauses its sound while it loads, and the page pays that time back during quiet passages. Each one is logged as `filled N ms` |
| Background button says it could not start | `lame` is not installed on the server (the page answers 503 and says so), or set `RETRO_LAME` to where it is |
| Page answers "busy" | `RETRO_MAX` listeners are connected already. A listener who left is noticed within a second or two |
| Page answers "not served under that name" (421) | You reach it through a proxy or another name: add that name, with its port if it has one, to `RETRO_HOSTS` |
| The two pointers drift again in the middle of a session | The viewer sent something the relay does not know and smoothing was switched off for that connection: the relay's output has a line saying what. Turn off viewer features such as remote resize, and reconnect |
| No smoothing at all, although the viewer connects through the relay | The display has a VNC password. The relay only smooths displays without one (it passes others through unchanged and says so) |

## Tested with

| Guest | QEMU | Viewer | Pointer | Sound |
|---|---|---|---|---|
| Windows 95 (640x480, 256 colours), PS/2 mouse, Sound Blaster 16 | 11, TCG | touch-screen VNC viewer; phone browser | through the relay 30 of 30 scripted moves, 30 of 30 taps and 29 of 30 drags on target; without it 6, 0 and 7 (see Measurements); "much better" by hand | plays; pause handling checked against recordings only, not yet by ear |

Tried it with something else (Windows 3.1, 98, NT 4, DOS, another QEMU version, KVM, another viewer)? Please open an
issue with the "Tested on" template, whether it worked or not, and if you can, the summary lines of
`tools/measure_pointer.py` with and without the relay. The step and gap that work may differ on your setup, and
those numbers help the next person.

## Running as services

`systemd/` holds two example units that run the scripts as a throw-away user with no privileges, a memory and task limit,
and network access limited to the loopback address:

    install -d /usr/local/lib/qemu-vnc-pointer-audio
    install -m 644 *.py /usr/local/lib/qemu-vnc-pointer-audio/
    install -m 644 systemd/*.service /etc/systemd/system/
    systemctl daemon-reload
    systemctl enable --now retro-pointer-relay retro-audio-web

Change the `Environment=` lines if you use other ports. What the scripts report goes to the journal
(`journalctl -u retro-pointer-relay -u retro-audio-web`).

## Tests

    python3 -m unittest discover -s tests -v

The tests need no QEMU: a pretend viewer and display for the relay, a stand-in sound source for the page. They check
that the scripts do what they are meant to; whether that fixes a real guest is what `tools/measure_pointer.py` measures.

## Safety

None of these scripts has a password or encryption, and the VNC display they expect has none either. They bind to
`127.0.0.1` on purpose. That address is shared by every user and every program on the machine: anyone with an account
there can see and control the guest and hear its sound. Use this only on a machine where that is acceptable.

Reach the scripts from other devices through an SSH tunnel or an HTTPS reverse proxy that you trust and that checks who is
connecting. Do not change them to listen on a network address. The sound page refuses requests made under a name it was
not told about (`RETRO_HOSTS`), which stops a web page elsewhere in your browser from reading it.

## Limits

- Tested with one guest on one QEMU version, and with pretend viewers in the tests. The numbers above may differ elsewhere.
- The relay cannot know where the guest pointer really is: it only makes sure every move arrives. If something else
  moves the guest pointer, reconnect the viewer to line them up again. Two viewers at once will confuse each other.
- The push into the corner covers screens up to 1280x1024.
- Displays with a VNC password, and viewers that connect straight to QEMU, get no help from the relay.
- Pointer and key messages are delivered in order but a little late (35 ms per step of a long move).

## How this was built

This started with a thrift store find: the *Clueless* CD-ROM game from 1997. I wanted to see whether I could play a
Windows 95 CD-ROM on my phone.

Getting it to run was the easy part: Windows 95 in a QEMU virtual machine and a VNC app for the picture. Playing it was
not. Taps landed in the wrong place, with two cursors drifting apart, and there was no sound. I did not find a ready
fix that fitted, so I used an AI assistant to tailor one.

- **The pointer.** Sending the guest's pointer across the screen in one step and reading back where it landed showed
  the pattern: a move takes effect for at most 127 pixels, and moves sent too close together are lost.
- **The sound.** I listened on the phone and reported what I heard. Each report was checked against recordings taken
  at the source, and each had a different cause. `CHANGELOG.md` keeps that history, including the fixes that were wrong.

The code was written with Claude, credited in the commits. My part was the problem, the testing on the real thing and
the decisions: what to build, what to keep off the network, and when a fix was not good enough. Before release the
repository went through an independent review, which found bugs that playing the game had not shown; those fixes and
their tests are in the history too.

## Licence

MIT, see `LICENSE`. The story of how each part came to be is in `CHANGELOG.md`.

---

<p align="center"><sub>Built for one 1997 CD-ROM. Should work for the rest of the decade too.</sub></p>
