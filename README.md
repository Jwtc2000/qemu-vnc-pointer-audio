<p align="center">
  <img src="assets/banner.svg" alt="qemu-vnc-pointer-audio: two fixes for old guests in QEMU over VNC" width="100%">
</p>

<p align="center">
  <img alt="Python 3.8 or newer" src="https://img.shields.io/badge/python-3.8%2B-FFD83D?labelColor=111111">
  <img alt="Python packages needed: none" src="https://img.shields.io/badge/python%20packages-none-00B3A4?labelColor=111111">
  <img alt="Tested on: Windows 95" src="https://img.shields.io/badge/tested%20on-Windows%2095-FF4FA3?labelColor=111111">
  <img alt="Licence: MIT" src="https://img.shields.io/badge/licence-MIT-7A3FF2?labelColor=111111">
  <a href="../../actions/workflows/tests.yml"><img alt="Tests" src="../../actions/workflows/tests.yml/badge.svg?branch=main"></a>
</p>

<p align="center">
  <a href="#words-used-here">Words used here</a> ·
  <a href="#do-you-need-this">Do you need this?</a> ·
  <a href="#quick-start">Quick start</a> ·
  <a href="#why-the-pointers-drift">Why the pointers drift</a> ·
  <a href="docs/measurements.md">Measurements</a> ·
  <a href="#sound">Sound</a> ·
  <a href="#troubleshooting">Troubleshooting</a> ·
  <a href="#safety">Safety</a> ·
  <a href="#how-this-was-built">How this was built</a>
</p>

# qemu-vnc-pointer-audio: two fixes for old guests in QEMU over VNC

- **Fix 1: the pointer.** The VNC cursor and the guest's cursor drift apart, and taps land in the wrong place.
- **Fix 2: the sound.** Your VNC viewer plays no sound from the guest.

**In plain words.** QEMU is a free program that imitates a whole computer, so that an old system such as Windows 95
(the *guest*) can run on a modern machine. VNC lets you see that guest's screen and work its mouse and keyboard from
somewhere else, for example from an app on a phone (the *viewer*). Do that with an old guest and two things go wrong:
the pointer you move and the pointer the guest draws drift apart, and with many viewers you hear nothing. This
repository has a fix for each. The terms are explained under [Words used here](#words-used-here).

Both are for old guest systems (Windows 95, Windows 3.1, DOS, NT 4) run in QEMU or Proxmox and used through a VNC viewer,
above all from a phone or tablet. So far they have been tested with Windows 95 only (see Tested with). The two fixes are
independent: use either one alone, or both together.

| Problem you see | Script | What it does |
|---|---|---|
| Two pointers that do not line up; clicks and taps land short | `vnc_pointer_relay.py` | Sits between the viewer and QEMU's VNC display and re-sends pointer moves in small, paced steps, so that the guest does not lose them and the two pointers stay together |
| No sound in the viewer, or you want the sound on a phone while a viewer app shows the picture | `qemu_vnc_audio.py` | Reads only the sound from a QEMU VNC display (QEMU's audio extension) and writes raw audio to standard output |
| | `audio_web.py` | Serves that sound as a web page: a low-delay player, and an MP3 stream that keeps playing while another app is in front |

Three Python scripts, standard library only (the MP3 stream also needs the `lame` program). Nothing listens on a
network address: the relay and the sound page bind to `127.0.0.1`.

## Words used here

From the basics to the technical ones, in the order they come up.

| Word | What it means here |
|---|---|
| QEMU | A free program that imitates a whole computer in software, so that another system can run inside it ([qemu.org](https://www.qemu.org/)) |
| Virtual machine (VM) | The imitated computer |
| Guest | The system that runs inside the virtual machine: here an old one, such as Windows 95 |
| Host | The real machine that runs QEMU |
| Proxmox VE | A system for running virtual machines on a server. It uses QEMU underneath |
| VNC | A standard way to see a computer's screen and work its mouse and keyboard over a network connection. QEMU can offer the guest's screen this way |
| Viewer | The VNC app you use: it shows the guest's screen and sends your pointer moves and key presses |
| Port | A numbered door on a machine. One program listens at it, and others connect to it. "TCP 5910" in the diagram means port 5910 |
| VNC display, `:11` | QEMU numbers the screens it offers over VNC. Display N answers on port 5900 + N, so `:11` is port 5911 |
| VNC password | An optional password on a VNC display. Weak protection: only its first eight characters count, and nothing sent after it is encrypted |
| Loopback address | `127.0.0.1`, also called localhost: an address that only programs on the same machine can reach |
| SSH tunnel | A way to reach such a port from another device, through an encrypted SSH login to the host |
| HTTPS reverse proxy | A web server placed in front of the sound page that adds encryption and decides who gets in |
| PS/2 mouse, relative mouse | The kind of mouse old systems expect. It only reports "moved by this much", never where the pointer is |
| USB tablet, absolute pointer | A pointing device that reports "the pointer is at this place". Newer guests can use QEMU's, and then nothing drifts |
| Step and gap | The relay sends a long pointer move as several short ones. The step is how far each one goes, the gap is the pause between them |
| Tap, drag | A tap is a press and release in one place. A drag is a move with the button held down |
| Software emulation (TCG) | QEMU translating the guest processor's instructions in software. Slower than KVM, where the host's processor runs them directly |
| `audiodev` | QEMU's name for a sound output. With `audiodev=` on a VNC display, QEMU sends the guest's sound to programs that connect there and ask for it |
| Raw audio, MP3, `lame` | Raw audio is sound as plain numbers, uncompressed. MP3 is the same sound compressed, and `lame` is the program that compresses it |
| Environment variable | A named setting handed to a program when it starts, for example `SMOOTH_GAP=0.05 python3 vnc_pointer_relay.py` |
| systemd service | On Linux, a way to keep a program running in the background and start it when the machine starts |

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
| Dotted arrow | `audio_web.py` starts that program for each listener that is playing (`lame` only for the MP3 stream) and passes the sound to and from it through pipes |
| Plain line | Inside QEMU: the display passes pointer moves to the emulated mouse and receives what the emulated sound card plays |

- **From another device,** the two connections on the left go through an SSH tunnel or an HTTPS proxy you trust (see Quick
  start and Safety); nothing here listens on a network address.
- **Pointer fix alone:** only the viewer, the relay and QEMU.
- **Sound fix alone:** no relay. QEMU's display is `:10`, so QEMU itself listens on 5910 and the sound reader connects to it.
- A sound reader counts as one of the relay's viewers (`SMOOTH_MAX`). It never sends pointer or key messages.

## Do you need this?

- **Pointer:** only if the guest uses QEMU's PS/2 mouse. Newer guests do not need it: give them QEMU's USB tablet
  (`-device usb-tablet`), which reports absolute positions, and nothing drifts. Windows XP and later use the tablet
  without extra drivers. Windows 95, Windows 3.1, DOS and NT 4 do not come with a driver for it; for Windows 98, reports
  differ on whether one has to be installed. Third-party drivers for an absolute pointer exist for some of these
  systems; if one works for your guest, use it. The relay is for when none does, or when you would rather not install
  anything in the guest. (Only Windows 95 was tried here.)
- **Sound:** only if your viewer does not play QEMU's VNC audio. Many do not: the audio part is QEMU's own addition to
  VNC, and a viewer has to support it specially. The phone viewer used here does not.

## You need

- Python 3.8 or newer on the machine that runs QEMU. Nothing to install: keep the three scripts in one folder. (The
  tests run on Python 3.8, 3.11, 3.13 and 3.15; the real guest was only ever used with 3.13.)
- A VNC display for the guest. The Quick start gives it no VNC password (see Safety for what that means). The pointer
  fix also works when it has one; the sound fix does not.
- For the sound fix: QEMU 4.2 (2019) or newer, which the options shown below need. Tested on QEMU 11 only.
- For the Background button of the sound page: the `lame` program (`apt install lame` or your system's equivalent).
- `sox` only if you want to try the command-line example under Sound.

## Quick start

| You want | Do steps | In step 1 |
|---|---|---|
| Both fixes | 1 to 5 | as shown |
| The pointer fix only | 1, 2, 3, 5 | `-vnc 127.0.0.1:11` alone is enough |
| The sound fix only | 1, 3, 4 | write `:10` in place of `:11`, so that QEMU itself listens on port 5910 |

Each script keeps running in its own terminal (or as a service, see Running as services).

1. **QEMU:** give the guest a VNC display on the loopback address (a second one, if it already has a display), with the
   sound device attached to it.

       -audiodev none,id=snd -device sb16,audiodev=snd -vnc 127.0.0.1:11,audiodev=snd

   (If you already have an `-audiodev`, use its id instead of adding one. Any emulated sound card should do; only
   `sb16` was tried.)

2. **Pointer relay:** viewers connect to port 5910, the relay passes them on to 5911.

       python3 vnc_pointer_relay.py

3. **Viewer:** connect to `127.0.0.1:5910`, no VNC password. From another device, go through an SSH tunnel:

       ssh -L 5910:127.0.0.1:5910 you@your-qemu-host

4. **Sound page** (needs the `lame` program for the MP3 stream):

       python3 audio_web.py          # then open http://127.0.0.1:8610/

   From a phone or another computer the page needs a way in as well: add `-L 8610:127.0.0.1:8610` to the tunnel in step 3,
   or put an HTTPS reverse proxy you trust in front of it (see Safety). The page only answers under the names
   `127.0.0.1:8610`, `localhost:8610` and `[::1]:8610`; when a proxy asks for it under another name, list that name in
   `RETRO_HOSTS`.

5. **In the guest:** set the pointer speed to its slowest setting, so the guest adds no acceleration of its own.

### On Proxmox VE

The same QEMU options go into the VM's `args`:

    qm set <vmid> --args '-audiodev none,id=snd -device sb16,audiodev=snd -vnc 127.0.0.1:11,audiodev=snd'

- This replaces any `args` the VM already has. If it has some, add these options to them instead.
- Stop and start the VM afterwards. A reboot inside the guest is not enough.
- Proxmox VE hands out ports 5900 to 5999 for its own console sessions, so on a busy host pick other numbers. Any free
  display number and ports work: set `SMOOTH_LISTEN`, `SMOOTH_TARGET` and `RETRO_VNC_PORT` to match.
- A viewer that connects straight to QEMU, such as the built-in web console, is not helped by the relay.

## Why the pointers drift

A guest without a tablet driver gets QEMU's relative PS/2 mouse. QEMU turns each pointer position from the viewer into
"moved by dx, dy". Measured on QEMU 11 in software emulation (TCG) with a Windows 95 guest (640x480):

- **A single move took effect for at most 127 pixels per axis.** Asked to move -467, +222, the guest pointer moved
  -127, +127.
- **Moves sent close together were lost.** Sent as steps with no pause, only the first step arrived. With steps of 60
  pixels sent 5 ms apart, 10 of 30 moves came up one step short. Steps sent 35 ms apart all arrived, at every step size
  tried.

A tap on a touch screen is one large jump, so it shows the problem every time.

**The effect was measured, not its cause.** QEMU's PS/2 mouse code
([`hw/input/ps2.c`](https://gitlab.com/qemu-project/qemu/-/blob/master/hw/input/ps2.c), the current source, read but
not traced on the running guest) does not drop the rest of a large move: one mouse packet carries at most 127 per axis,
and the remainder goes out in further packets straight away. On this guest the pointer moved only as far as the first
packet. One explanation would fit both observations: packets that follow each other with no pause are lost on the way
to the guest, in the emulated keyboard controller or in the guest's mouse driver. That was not tested.

What `vnc_pointer_relay.py` does about it:

- It passes the VNC connection through untouched, except for the viewer's pointer messages.
- It reads along while the viewer and the display greet each other, to learn the screen size and where the viewer's
  messages begin. A display with a VNC password works too: the viewer answers the display's challenge, and the relay
  passes both on without knowing the password.
- Those it re-sends as steps of at most 110 pixels, 35 ms apart. Moves that arrive faster than that are merged: only
  the newest place counts.
- A button press or release is never merged and always happens at its own place. Key presses keep their order around it.
- When a viewer first moves the pointer, the relay pushes the guest pointer into the top left corner once, so both
  sides start from the same known place. The push is as long as the screen the display reported when the viewer
  connected, and never shorter than 1280x1024.

Keep the guest's own pointer acceleration off as well (Quick start, step 5): the relay assumes that one pixel of
movement sent is one pixel moved.

### Measured

`tools/measure_pointer.py` sends a fixed list of pointer moves, taps and drags and reads the picture back over the same
VNC connection to find what the guest really did with them.

Conditions: Windows 95 at 640x480, QEMU 11 in software emulation, pointer speed at its slowest, 30 of each, one run.
The host was slowed on purpose: the two CPU cores that run the guest were held at 1.4 GHz in place of 3.5 GHz
([why, and what it means for the numbers](docs/measurements.md#set-up)).

| | Straight to QEMU | Through the relay |
|---|---|---|
| Pointer moves that landed on target | 6 of 30 | 30 of 30 |
| Taps that left a dot at the target | 0 of 30 | 30 of 30 |
| Drags that began and ended where asked (within 1 px) | 7 of 30 | 29 of 30 |

Without the relay the 6 moves that landed were the 6 short ones, and every tap became a short drag from the wrong place.

**[docs/measurements.md](docs/measurements.md)** has the method, the step and gap trials behind the relay's settings,
what these numbers do and do not show, and how to repeat them on your own guest. The readings themselves are in
[`measurements/`](measurements/), one line per move.

### The relay's settings

Set through environment variables:

| Setting | Default | Meaning |
|---|---|---|
| `SMOOTH_LISTEN` | 5910 | Port the relay listens on, on `127.0.0.1` |
| `SMOOTH_TARGET` | 5911 | Port of QEMU's display, on `127.0.0.1` |
| `SMOOTH_STEP` | 110 | Largest step in pixels, 1 to 127 |
| `SMOOTH_GAP` | 0.035 | Seconds between steps |
| `SMOOTH_MAX` | 8 | Viewers at once (a sound reader counts as one) |

What the relay can follow:

- **The greeting:** VNC protocol versions 3.3, 3.7 and 3.8, signing in with no password or with a VNC password.
- **The viewer's messages:** the standard ones, the common extensions (desktop size, continuous updates, fence) and
  QEMU's own (extended key events, audio).

On anything else it stops interpreting, passes the rest of that connection through unchanged and says so on standard
error. That includes the other ways of signing in that QEMU offers, TLS and SASL, which encrypt what follows.

## Sound

Try the sound reader from the command line first, while the guest is playing something:

    python3 qemu_vnc_audio.py --port 5910 --stats 10      # what is heard in 10 seconds
    python3 qemu_vnc_audio.py --port 5910 | play -t raw -r 44100 -e signed -b 16 -c 2 -      # play it with sox

The page from `audio_web.py` has two buttons:

- **Low delay** plays raw audio through the browser's Web Audio interface. The page aims to play 0.12 s behind what it
  receives, and skips pieces when more than 0.6 s has piled up. A phone browser may silence it when the page is not in
  front.
- **Background** is an ordinary MP3 stream that keeps playing behind other apps. It starts with a 3 s cushion of silence,
  so it is at least 3 s behind. On a phone: start it, then switch to the viewer app.

Those delays are the page's own settings. Measured on the machine that runs QEMU, the page added under 10 ms to the raw
stream and 2.98 s to the MP3 stream. The delay at the listener's ear (network, browser, the device's audio) was not measured.

Set through environment variables:

| Setting | Default | Meaning |
|---|---|---|
| `RETRO_WEB_PORT` | 8610 | Port the page listens on, on `127.0.0.1` |
| `RETRO_VNC_PORT` | 5910 | VNC port the sound is read from, on `127.0.0.1` |
| `RETRO_PREFILL` | 3 | Seconds of silence at the start of the MP3 stream (the cushion) |
| `RETRO_MAX` | 3 | Listeners at once |
| `RETRO_HOSTS` | none | Extra names the page answers under, comma separated. `*` accepts any name, which switches off the protection described under Safety |
| `RETRO_LAME` | found on the search path | Where the `lame` program is |
| `RETRO_RELAY` | next to `audio_web.py` | Where `qemu_vnc_audio.py` is |

The sound is passed on exactly as the guest plays it. There is no volume setting, on purpose (see `CHANGELOG.md`).

## Troubleshooting

| What you see | What to do |
|---|---|
| Pointer still off by a little after every move | Guest pointer speed is not at its slowest setting, or the viewer connects to QEMU directly instead of to the relay |
| Pointer lands short now and then | Steps are still being lost, for example on a busy or slower machine: raise `SMOOTH_GAP` (try 0.05). A smaller `SMOOTH_STEP` did not help in the measurements here |
| Pointer goes to the top left corner when you first move it | Intended, once per connection: that is how the relay learns where the guest pointer is. It takes under half a second on screens up to 1280x1024, longer on larger ones |
| `qemu_vnc_audio.py --stats` hears nothing | QEMU sends no audio while the guest plays nothing. Play a sound in the guest first. Then check that the `-vnc` option carries `audiodev=` |
| The music is very quiet | Some old games mix quiet music under full-volume speech (the one tried here does). Turn the device volume up; boosting it in the stream clips or pumps, which is why there is no setting for it |
| Sound stops when the phone switches apps | Use the **Background** button, not **Low delay** |
| Sound is seconds behind the picture | Expected in Background mode (the cushion). Low delay mode is close to the picture but needs the page in front |
| Short silences in the music | The guest pauses its sound while it loads. The Background stream pays that time back with silence during quiet passages and logs each one as `filled N ms` |
| Background button says it could not start | `lame` is not installed on the server (the page answers 503 and says so), or set `RETRO_LAME` to where it is |
| Page answers "busy" | `RETRO_MAX` listeners are connected already. A listener who left is noticed within a second or two |
| Page answers "not served under that name" (421) | You reach it through a proxy or another name: add that name, with its port if it has one, to `RETRO_HOSTS` |
| The two pointers drift again in the middle of a session | Either something else moved the guest pointer (a program in the guest, or a second viewer): reconnect to line them up. Or the viewer sent something the relay does not know and smoothing was switched off for that connection: the relay's output has a line saying what. Turn off viewer features such as remote resize, and reconnect |
| No smoothing at all, although the viewer connects through the relay | The relay could not follow the greeting: the display signs viewers in with TLS or SASL, or the viewer asked for a protocol version the relay does not know. It passes such connections through unchanged, and its output has a line saying why |

## Tested with

| Guest | QEMU | Viewer | Pointer | Sound |
|---|---|---|---|---|
| Windows 95 (640x480, 256 colours), PS/2 mouse, Sound Blaster 16 | 11, TCG | touch-screen VNC viewer; phone browser | through the relay 30 of 30 scripted moves, 30 of 30 taps and 29 of 30 drags on target; without it 6, 0 and 7 ([measurements](docs/measurements.md)); "much better" by hand | plays; pause handling checked against recordings only, not yet by ear |

Two things were tried without a real guest:

- **A VNC password:** against QEMU 11 itself, with no guest system in it. Through the relay, a scripted viewer signed
  in with protocol versions 3.3, 3.7 and 3.8, with and without a password, and the relay split a pointer jump into
  steps each time. A wrong password was turned away.
- **Screens larger than 1280x1024:** against the pretend guest of the tests only.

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

59 tests, standard library only, about a minute. They need no QEMU. One of them, the MP3 stream, is skipped when `lame`
is not installed.

| File | What it checks |
|---|---|
| `tests/test_relay.py` | The relay between a pretend viewer and a pretend display: the greeting in each protocol version, with and without a VNC password, then message by message |
| `tests/test_audio_web.py` | The sound page's pacing of lost time, and the web server with a stand-in sound source |
| `tests/test_audio_reader.py` | The sound reader against a pretend display that plays a known sound |
| `tests/test_measure_pointer.py` | The measurement script against a pretend guest, with and without the 127-pixel limit, alone and through the relay |
| `tests/test_docs.py` | This documentation: links inside the repository lead somewhere, the settings tables give the scripts' real defaults, and the number of tests above is right |
| `tests/test_style.py` | The code style: lines of at most 100 characters, one statement per line, a description and type hints on every function |

The pretend guest (`tests/fake_vnc.py`) has a relative mouse that moves at most 127 pixels per message, which is the
effect measured on the real guest. It does not lose moves that follow each other too quickly. So the tests check that
the scripts do what they are meant to; whether that fixes a real guest is what `tools/measure_pointer.py` measures
([docs/measurements.md](docs/measurements.md)).

The pretend display can also ask for a VNC password. A real display uses the DES cipher for that; the pretend one uses
a stand-in from the standard library, which is enough here because the relay never does that calculation: it only
passes the challenge and the answer on.

The same tests run on GitHub for every push to `main` and every pull request, on Python 3.8, 3.11, 3.13 and 3.15
(`.github/workflows/tests.yml`). The type hints of the scripts are checked there as well, with mypy in strict mode.
mypy is not part of Python's standard library, so the command above does not run it.

## Safety

None of these scripts has a password or encryption of its own, and in the Quick start the VNC display has none either.
They bind to `127.0.0.1` on purpose. That address is shared by every user and every program on the machine: anyone
with an account there can see and control the guest and hear its sound. Use this only on a machine where that is
acceptable.

A VNC password on the display (QEMU's `password=on`) changes that only a little: its first eight characters are all
that count, and nothing sent after the sign-in is encrypted. The relay works with one; the sound scripts do not. It is
no reason to let any of this listen on a network address.

Reach the scripts from other devices through an SSH tunnel or an HTTPS reverse proxy that you trust and that checks who is
connecting. Do not change them to listen on a network address. The sound page refuses requests made under a name it was
not told about (`RETRO_HOSTS`), which stops a web page elsewhere in your browser from reading it (an attack known as
DNS rebinding).

## Limits

- Tested with one guest on one QEMU version, and with pretend viewers in the tests. The numbers above may differ elsewhere.
  That guest has a 640x480 screen and no VNC password: larger screens and password sign-in were tried only as
  described under Tested with.
- The relay cannot see where the guest pointer really is: it only sends the moves in a way the guest does not lose.
  If something else moves the guest pointer, reconnect the viewer to line them up again. Two viewers moving the pointer
  at once put each other out of line.
- Viewers that connect straight to QEMU get no help from the relay. Nor do connections that sign in with TLS or SASL:
  the relay passes those through unchanged.
- The sound reader and the measurement script need a display without a VNC password.
- If the guest switches to a screen larger than 1280x1024 after a viewer has connected, the push into the corner may
  fall short: reconnect the viewer.
- Pointer and key messages are delivered in order but a little late: 35 ms for each further step of a long move, so
  about 0.2 s for a jump across a 640-pixel screen.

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
the decisions: what to build, what to keep off the network, and when a fix was not good enough. Before publication the
repository went through a separate AI code review, with every finding checked a second time. It found bugs that playing
the game had not shown; those fixes and their tests are in the history too.

## Licence

MIT, see `LICENSE`. The story of how each part came to be is in `CHANGELOG.md`.

---

<p align="center"><sub>Built for one 1997 CD-ROM. Should work for the rest of the decade too.</sub></p>
