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
  <a href="#tablet-mode">Tablet mode</a> ·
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
| The same, and you can install a driver for a Wacom serial tablet in the guest | `vnc_pointer_relay.py` in [tablet mode](#tablet-mode) | Also plays such a tablet on the guest's serial port and tells the guest where the pointer is: one jump, no steps, nothing to drift. Optional |
| No sound in the viewer, or you want the sound on a phone while a viewer app shows the picture | `qemu_vnc_audio.py` | Reads only the sound from a QEMU VNC display (QEMU's audio extension) and writes raw audio to standard output |
| | `audio_web.py` | Serves that sound as a web page: a low-delay player, and an MP3 stream that keeps playing while another app is in front |

Three Python scripts, standard library only (the MP3 stream also needs the `lame` program). Nothing listens on a
network address: the relay and the sound page bind to `127.0.0.1`. (In tablet mode QEMU and the relay also meet on a
Unix socket, which is a file on the same machine and not a port.)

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
| Serial port, COM1 | The plug old computers had for a mouse, a modem or a drawing tablet. Windows calls the first one COM1. QEMU can give the guest one and connect its other end to a program on the host |
| Driver | A piece of software inside the guest that lets it use a device, here a tablet |
| Wacom serial tablet, pen report | A drawing tablet that plugs into a serial port. Many times a second it sends a pen report: where the pen is and which of its buttons are pressed. To the guest that is an absolute pointer |
| Unix socket | A connection point that is a file on the host. Only programs on the same machine that are allowed to open the file can connect to it. One program listens on it (and creates the file), the other connects |
| Sound Blaster 16 | A sound card of the 1990s. QEMU can imitate one for the guest (`-device sb16`); the guest here has it |
| Reset | Starting the guest system afresh as if the reset button of a real computer had been pressed: nothing in it is saved first |
| Main thread | The part of QEMU that looks after its devices and connections. The guest's processor is imitated by another part |
| Monitor | QEMU's own command line. It takes commands such as "reset the guest" while the guest runs, and answers questions about QEMU's state |
| Migration | QEMU sending its running guest, memory and all, to another QEMU. Nothing here uses it; it comes up because the QEMU fault below stops one |
| `socat` | A small program that connects two things to each other. The scripts for the QEMU fault use it as the other end of a socket |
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
    accDescr: The VNC viewer connects to the pointer relay on TCP port 5910, and the relay connects to the VNC display of QEMU on TCP port 5911. In tablet mode only, the relay also connects to a Unix socket on which QEMU offers the guest's serial port. The web browser connects to audio_web.py over HTTP on TCP port 8610. For each listener that is playing, audio_web.py starts qemu_vnc_audio.py, which connects to port 5910 like a viewer and asks for the sound only. For the MP3 stream audio_web.py also starts the lame encoder. Everything on the machine that runs QEMU listens on 127.0.0.1 only.
    V["VNC viewer<br/>picture, pointer, keys"]
    B["Web browser<br/>sound player"]
    subgraph host["Machine that runs QEMU: every listener is on 127.0.0.1"]
        R["vnc_pointer_relay.py<br/>paces pointer moves"]
        W["audio_web.py<br/>sound page"]
        A["qemu_vnc_audio.py<br/>sound reader"]
        L["lame<br/>MP3 encoder"]
        subgraph qemu["QEMU"]
            Q["VNC display :11<br/>with audiodev="]
            S["Serial port<br/>tablet mode only"]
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
    R -- "Unix socket, tablet mode only" --> S
    S -- "pen reports in" --- G
```

| In the diagram | Means |
|---|---|
| Solid arrow | A TCP connection, opened by the side the arrow starts from. The answer (picture, sound) comes back over the same connection. The arrow to the serial port is a Unix socket: the relay opens it and sends its pen reports over it (it can be wired the other way round: [Which side listens](#which-side-listens)) |
| Dotted arrow | `audio_web.py` starts that program for each listener that is playing (`lame` only for the MP3 stream) and passes the sound to and from it through pipes |
| Plain line | Inside QEMU: the display passes pointer moves to the emulated mouse and receives what the emulated sound card plays; the serial port passes pen reports to the guest's tablet driver |

- **From another device,** the two connections on the left go through an SSH tunnel or an HTTPS proxy you trust (see Quick
  start and Safety); nothing here listens on a network address.
- **Pointer fix alone:** only the viewer, the relay and QEMU.
- **Tablet mode** is optional and off unless `SMOOTH_TABLET_CONNECT` (or `SMOOTH_TABLET`) is set: without it there is
  no serial port and no socket.
- **Sound fix alone:** no relay. QEMU's display is `:10`, so QEMU itself listens on 5910 and the sound reader connects to it.
- A sound reader counts as one of the relay's viewers (`SMOOTH_MAX`). It never sends pointer or key messages.

## Do you need this?

- **Pointer:** only if the guest uses QEMU's PS/2 mouse. Newer guests do not need it: give them QEMU's USB tablet
  (`-device usb-tablet`), which reports absolute positions, and nothing drifts. Windows XP and later use the tablet
  without extra drivers. Windows 95, Windows 3.1, DOS and NT 4 do not come with a driver for it; for Windows 98, reports
  differ on whether one has to be installed. Third-party drivers for an absolute pointer exist for some of these
  systems; if one works for your guest, use it. The relay is for when none does, or when you would rather not install
  anything in the guest. (Only Windows 95 was tried here.)
- **Tablet mode:** only if you can get a driver for a Wacom serial tablet for your guest and are willing to install
  it there. It replaces the steps by a single jump, at the price of that driver. The one combination tried is
  Windows 95 with Wacom's own PenPartner driver. See [Tablet mode](#tablet-mode).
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

## Tablet mode

Optional, and a different cure for the same trouble. The steps above work around a mouse that can only say "moved by
this much". In tablet mode the guest gets a second pointing device that says "the pointer is here": a Wacom drawing
tablet on its serial port, played by the relay. Each pointer message from the viewer becomes a pen report, so a tap
anywhere on the screen is one jump. There are no steps and no push into the corner, and nothing can drift, because
the relay no longer has to keep count of where the guest's pointer is.

**What is borrowed.** The idea is QEMU's, which has had a tablet of this kind built in since 2017. The driver in the
guest is Wacom's. What the tablet answers to that driver's questions, and a few lines around those answers, are taken
from QEMU's source file for it, which is under the MIT licence. This repository's own part is a tablet that runs
outside QEMU, inside the relay, and what it took to make Wacom's Windows 95 driver click in the right place every
time. [CREDITS.md](CREDITS.md) lists it piece by piece.

**Try QEMU's own tablet first.** It needs nothing from here: `-chardev wctablet,id=tablet -serial chardev:tablet`.
With the one driver tried here it put the pointer in the right place and had the button the wrong way round. Other
drivers may get on with it, and then you do not need this.

**It did not make taps more accurate here.** In the scripted measurements both ways put every move and every tap on
the pixel asked for (table below). What changes is how the pointer gets there, and what it depends on.

### Setting it up

1. **QEMU:** give the guest a first serial port whose other end is a socket file that QEMU listens on, in addition
   to the options of the Quick start. On Proxmox VE these go into the VM's `args` as well.

       -chardev socket,id=tablet,path=/path/to/tablet.sock,server=on,wait=off -serial chardev:tablet

   `server=on` makes QEMU the side that listens, and `wait=off` lets it start the guest without waiting for the
   relay. QEMU creates the file each time it starts. This is QEMU 11's spelling, the only one tried; `-chardev help`
   and your version's documentation say what an older QEMU calls it.

2. **Relay:** give it the same path.

       SMOOTH_TABLET_CONNECT=/path/to/tablet.sock python3 vnc_pointer_relay.py

   It does not matter which of the two is started first, or which is restarted. While there is nothing to connect
   to, the relay tries again once a second; its output says why, once, and `tablet: QEMU connected` when it is in.

   The relay has to be allowed to write to the socket file, and the file belongs to the user QEMU runs as. When
   both run as the same user there is nothing to do. When QEMU runs as root (as on Proxmox VE) and the relay as
   another user, hand the file over each time QEMU has started; [Running as services](#running-as-services) shows
   one way. Until then the relay's output says `Permission denied`, and it connects within a second of being let
   in.

3. **In the guest:** install a driver for a Wacom serial tablet on COM1, then restart the guest system. Tried here:
   Wacom's PenPartner driver for Windows 95, version 2.50, installed with its own set-up program as "Tablet Only".
   The driver is Wacom's and is not part of this repository.

4. **Check:** when the guest system has started, the relay's output says
   `tablet: the guest's driver asked for pen reports; pointer moves go to it`.

Keep the guest's pointer speed at its slowest setting all the same (Quick start, step 5): the mouse is still there,
and it is used whenever the tablet is not.

### Which side listens

The socket can be wired the other way round: the relay listens (`SMOOTH_TABLET`) and QEMU connects. That is how
tablet mode was first built and how the counts below were taken, and it still works. But one form of it runs into a
fault in QEMU, so it is no longer the way shown above:

| Wiring | QEMU's `-chardev socket` gets | The relay gets | When the relay stops or is restarted while the guest plays sound |
|---|---|---|---|
| **QEMU listens, the relay connects** (shown above) | `server=on,wait=off` | `SMOOTH_TABLET_CONNECT` | QEMU carries on, and the relay connects again |
| The relay listens, QEMU connects once | neither of the two options | `SMOOTH_TABLET` | QEMU carries on. The serial port then has no tablet until QEMU itself is started again. QEMU does not start at all unless the relay is already running |
| The relay listens, QEMU connects again and again | `reconnect-ms=1000` | `SMOOTH_TABLET` | **QEMU stops for good.** It keeps one processor core fully busy, never connects again, and the guest stands still until it is reset |

A relay that is told to listen says so in its output, with this warning. The last row is how the guest here was
wired at first. It worked until the relay was restarted while the game played music: Windows stood still at once.
What was measured, on QEMU 11.1 on 14 and 15 December 2026:

- **On the real guest:** the relay restarted while the game played music, twice: Windows stood still both times.
  The relay restarted while Windows sat silent at its desktop, twice: nothing happened, QEMU connected again.
- **Without a guest system and without the relay:** the same, with a 512-byte program that makes QEMU's Sound
  Blaster 16 play and a script as the other end of the socket. So the cause is in QEMU and not in the relay or in
  Windows. A QEMU that listens, or one that connects only once, stayed healthy in the same check.
- **On the real guest wired as shown above** (QEMU listens), while the game played music: the relay restarted twice,
  stopped for 30 seconds and started again, and killed once. QEMU carried on each time. Its main thread used 2 to
  4 % of a processor core, the relay was connected again in the second it was started, the sound card went on at
  the same rate (by QEMU's own count: nobody was listening), and Windows went on reacting to keys
  ([readings](docs/measurements.md#the-relay-as-the-side-that-connects)).
- **The way out when it has happened** is to reset the guest (`system_reset` in QEMU's monitor, `qm reset <vmid>` on
  Proxmox VE). QEMU was itself again within two seconds; what was open in the guest is lost.

The fault was first met on a distribution's build of QEMU 11.1.3. It was then looked for, and found, in QEMU built
from the QEMU project's own source: version 11.1.4, the newest release on 15 December 2026, and 11.2.0-rc4, the
newest state of that source on the same day. Only the Sound Blaster 16 was tried as the sound card. This script
checks your QEMU, in under a minute and without a guest system:

    python3 tools/check_qemu_reconnect.py

It starts a throw-away QEMU five times, takes the other end of its serial socket away, and prints for each of the
wirings above whether QEMU connected again and how busy it was. It ends with status 1 when it saw the fault, and
with 2 when it could not check. It needs Linux and QEMU 9.2 or newer: an older QEMU does not know `reconnect-ms`
under that name, and the script was not taught the old one.

Two more scripts were written to report the fault to the QEMU project. They need a shell and `socat`, and no
Python:

| Script | What it does | Its status |
|---|---|---|
| `sh tools/qemu_fault_repro.sh` | Five cases with a 512-byte guest program that plays the sound: the three wirings above, and QEMU sending its running guest to another QEMU (a "migration") with and without sound. The migration hangs in the same way | 0 when the fault showed where the sound plays and nowhere else, 1 when a case went another way, 2 when it could not check |
| `bash tools/qemu_report_steps.sh` | Takes the steps out of the report's page and runs them as they stand. They need no disk: the sound card is set playing from QEMU's monitor | 0 when every case went as the report says, 1 when one did not, 2 when it could not check |

The report itself is [docs/qemu-bug-report.md](docs/qemu-bug-report.md). What the QEMU project asks of a report, how
each point was met, and what is left for the person who sends it is in
[docs/reporting-to-qemu.md](docs/reporting-to-qemu.md). It has not been sent yet. The readings, and what in QEMU's
source causes the fault, are in [docs/measurements.md](docs/measurements.md#a-qemu-fault-met-in-tablet-mode).

### How it behaves

- **Buttons:** the left button is the pen's tip, the right button the pen's side switch, which Wacom's driver turns
  into a right click. The middle button and the wheel are not passed on while the tablet is in use.
- **When the mouse is used instead:** before the guest's driver has asked for pen reports, after it has stopped them
  (Wacom's driver does that when Windows shuts down), when QEMU and the relay are not connected, and when the guest
  leaves a report unread for two seconds. Pointer messages then go to the mouse in paced steps, as without tablet mode.
- **After the relay was restarted** the pointer goes by the mouse until the guest system is restarted: the driver asks
  for pen reports once, when it starts, and the new relay has not heard it. (Restart the relay under a running guest
  only when QEMU is the side that listens: see [Which side listens](#which-side-listens).)
- **The driver wants its tablet at every start.** Once installed, Wacom's driver looks for the tablet whenever
  Windows starts and shows "Tablet not found" when the relay is not there to answer. Have the relay running first.
- **Each button state is sent twice,** 20 ms apart. Wacom's driver was measured to act now and then as if a report
  had not come; a real tablet repeats itself all the time, so it never mattered there. A tap therefore takes about a
  tenth of a second to deliver. Taps sent faster than that queue up and arrive late, none lost.

### Measured in tablet mode

Same guest and conditions as [above](#measured), with Wacom's driver installed and the relay's default settings.
One run each, 13 December 2026.

| | Relay, mouse steps | Relay, tablet mode |
|---|---|---|
| Pointer moves that landed on target | 30 of 30 | 60 of 60 |
| Taps that left a dot at the target | 30 of 30 | 30 of 30 |
| Drags that began and ended where asked (within 1 px) | 29 of 30 | 29 of 30 |
| Quick taps, one after the other, that left their dot | 350 of 350 | 600 of 600 |

- The one drag short of 30 is the same drag in both columns, and most likely a limit of the reading, not of the drag:
  it ends on the line of an earlier drag, where the script cannot see a new mark
  ([details](docs/measurements.md#tablet-mode)).
- Before each button state was sent twice, 5 quick taps of 550 left no dot (an earlier form of the same check,
  whose readings were not kept). That is what the repeating is for.
- In the game the relay was made for, taps on its on-screen keyboard typed the six letters asked for and erased them
  again. That was tried once, with a script as the viewer.
- Everything above was sent by a script. A hand on a touch screen was tried for one session only, which gave an
  impression and no count (see [Tested with](#tested-with)).

### The tablet's settings

| Setting | Default | Meaning |
|---|---|---|
| `SMOOTH_TABLET_CONNECT` | none | Path of a Unix socket that QEMU listens on (`server=on,wait=off`). The relay connects to it, and tries again every second while it cannot. The wiring to prefer |
| `SMOOTH_TABLET` | none | Path of a Unix socket for the relay to create and listen on, for a QEMU that connects. See [Which side listens](#which-side-listens) before using it. Setting both is refused. Neither set: no tablet, and nothing in this section applies |
| `SMOOTH_TABLET_GAP` | 0.02 | Seconds between two pen reports |
| `SMOOTH_TABLET_AREA` | 167.9,166.1,4872.9,3613.0 | The part of the tablet that the guest's driver spreads over the screen: left, top, right, bottom, in the tablet's own units. Measured for Wacom's Windows 95 driver 2.50. For another driver, `tools/measure_pointer.py --tablet-area` works it out ([how](docs/measurements.md#repeat-it-on-your-own-guest)) |

## Sound

Try the sound reader from the command line first, while the guest is playing something:

    python3 qemu_vnc_audio.py --port 5910 --stats 10      # what is heard in 10 seconds
    python3 qemu_vnc_audio.py --port 5910 | play -t raw -r 44100 -e signed -b 16 -c 2 -      # play it with sox

The page from `audio_web.py` has two buttons:

- **Low delay** plays raw audio through the browser's Web Audio interface. The page aims to play 0.12 s behind what it
  receives, and skips pieces when more than 0.6 s has piled up. A phone browser may silence it when the page is not in
  front.
- **Background** is an ordinary MP3 stream that keeps playing behind other apps. It starts with a 3 s cushion of silence,
  so it is at least 3 s behind. On a phone: start it, then switch to the viewer app. When the guest's sound pauses,
  this stream pays the time back so that the cushion lasts: see [When the guest's sound pauses](#when-the-guests-sound-pauses).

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

The volume is never changed. There is no setting for it, on purpose (see `CHANGELOG.md`). The raw stream is the
guest's sound exactly as it comes; the MP3 stream is the same sound with lost time paid back, as described next.

### When the guest's sound pauses

A guest that is busy (loading the next screen, for example) stops playing for a moment and then goes on where it
stopped. Nothing is lost, but from then on the sound is late, and each pause uses up some of the Background stream's
cushion. So the stream pays the time back, in the way that is heard least:

| What is playing | How the time is paid back | Line in the page's output |
|---|---|---|
| Nothing (silence for 0.12 s or more) | The silence is made longer | `filled N ms while nothing was playing` |
| Music, speech, anything else | A slice of 12 to 30 ms that was just played is played once more, at a place where it fits the sound that follows, at most every quarter of a second. The sound runs a few percent slower for some seconds. Nothing is cut out and there is no gap | `stretched by N ms (K slices repeated)` |
| Anything, when more than 2 s are owed | A silence of at most 1 s, faded out and in | `filled N ms inside the sound` |

Before this, a silence went into the music as soon as only quiet music was playing, which is heard as a hole in the
music after every pause.

Nothing is paid back until the sound has been late for 0.2 s. When QEMU itself halts for a moment (0.23 s here for a
screenshot taken through its monitor), the missing sound arrives in one piece right afterwards and nothing is owed.

Saying a matching slice twice is a known way to stretch sound without changing its pitch (in the literature:
waveform-similarity overlap-add). The code that does it here is this repository's own: see [CREDITS.md](CREDITS.md).

Checked so far: the tests feed a steady tone with a pause in it and require what comes out to be one clean tone,
without a silence and without a click. The same was done with two recordings of the game tried here (one of music
alone, run at two loudness levels, and one with speech in it), with 15 pauses of 0.25 to 0.6 s put in by hand over
the three runs: 7 s owed in all, never more than 0.73 s at one time, no silence put into the sound, and the sharpest
bend in the wave no sharper than in the recording (a click would be). While time was paid back the sound ran 7 to
8 % slower. Those recordings are the game's own sound and are not in this repository. How it sounds has not been
judged by ear yet.

## Troubleshooting

| What you see | What to do |
|---|---|
| Pointer still off by a little after every move | Guest pointer speed is not at its slowest setting, or the viewer connects to QEMU directly instead of to the relay |
| Pointer lands short now and then | Steps are still being lost, for example on a busy or slower machine: raise `SMOOTH_GAP` (try 0.05). A smaller `SMOOTH_STEP` did not help in the measurements here |
| Pointer goes to the top left corner when you first move it | Intended, once per connection: that is how the relay learns where the guest pointer is. It takes under half a second on screens up to 1280x1024, longer on larger ones |
| `qemu_vnc_audio.py --stats` hears nothing | QEMU sends no audio while the guest plays nothing. Play a sound in the guest first. Then check that the `-vnc` option carries `audiodev=` |
| The music is very quiet | Some old games mix quiet music under full-volume speech (the one tried here does). Look for a volume setting inside the game first: the one tried here has a music volume of its own, which stood at 5 of 8 steps; the top step made the music about three times as loud and left speech as it was. Otherwise turn the device volume up; boosting it in the stream clips or pumps, which is why there is no setting for it |
| Sound stops when the phone switches apps | Use the **Background** button, not **Low delay** |
| Sound is seconds behind the picture | Expected in Background mode (the cushion). Low delay mode is close to the picture but needs the page in front |
| The music drags for a few seconds now and then | The guest paused its sound (it does while it is busy), and the Background stream is paying that time back by stretching: see [When the guest's sound pauses](#when-the-guests-sound-pauses). Each time is logged as `stretched by N ms` |
| A silence in the middle of the sound | More than 2 s were owed at once (logged as `filled N ms inside the sound`): the guest stood still for that long, or the machine that runs the page could not keep up |
| Background button says it could not start | `lame` is not installed on the server (the page answers 503 and says so), or set `RETRO_LAME` to where it is |
| Page answers "busy" | `RETRO_MAX` listeners are connected already. A listener who left is noticed within a second or two |
| Page answers "not served under that name" (421) | You reach it through a proxy or another name: add that name, with its port if it has one, to `RETRO_HOSTS` |
| The two pointers drift again in the middle of a session | Either something else moved the guest pointer (a program in the guest, or a second viewer): reconnect to line them up. Or the viewer sent something the relay does not know and smoothing was switched off for that connection: the relay's output has a line saying what. Turn off viewer features such as remote resize, and reconnect |
| Windows says "Tablet not found" when it starts | Wacom's driver looks for its tablet at every start. The relay was not running in tablet mode, or QEMU and the relay were not connected (the relay's output says `tablet: QEMU connected` when they are). Start the relay, then restart the guest system |
| The relay's output says `tablet: no connection to QEMU's socket ... yet` | It says why, and keeps trying every second; nothing needs restarting. `No such file or directory`: QEMU is not running, or its `-chardev` names another path. `Permission denied`: the relay's user may not write to the file QEMU made: hand it over (Tablet mode, step 2). `Connection refused`: the file was left behind by a QEMU that was killed |
| The guest stands still, and QEMU keeps one processor core busy, after the relay stopped or was restarted | The QEMU fault described under [Which side listens](#which-side-listens). Reset the guest; what was open in it is lost. Then let QEMU be the side that listens |
| In tablet mode the pointer is off by an amount that grows across the screen | The guest's driver spreads another part of the tablet over the screen than the relay assumes. Run `tools/measure_pointer.py` with `--tablet-area` and set `SMOOTH_TABLET_AREA` to what it prints |
| The pointer moves in steps again after the relay was restarted | Expected: the guest's driver asks for pen reports once, when the guest system starts. Restart the guest system |
| No smoothing at all, although the viewer connects through the relay | The relay could not follow the greeting: the display signs viewers in with TLS or SASL, or the viewer asked for a protocol version the relay does not know. It passes such connections through unchanged, and its output has a line saying why |

## Tested with

| Guest | QEMU | Viewer | Pointer | Sound |
|---|---|---|---|---|
| Windows 95 (640x480, 256 colours), PS/2 mouse, Sound Blaster 16 | 11, TCG | touch-screen VNC viewer; phone browser | through the relay 30 of 30 scripted moves, 30 of 30 taps and 29 of 30 drags on target; without it 6, 0 and 7 ([measurements](docs/measurements.md)); "much better" by hand | plays; pause handling checked against recordings only, not yet by ear |

| The same guest with Wacom's PenPartner driver 2.50 on COM1 | 11, TCG | a script as the viewer; by hand from a touch-screen VNC viewer for one session | tablet mode: 60 of 60 scripted moves, 30 of 30 taps, 29 of 30 drags and 600 of 600 quick taps on target ([measurements](docs/measurements.md#tablet-mode)); in the game, taps on its on-screen keyboard typed what was asked | not affected |

Three things were tried without a real guest:

- **A VNC password:** against QEMU 11 itself, with no guest system in it. Through the relay, a scripted viewer signed
  in with protocol versions 3.3, 3.7 and 3.8, with and without a password, and the relay split a pointer jump into
  steps each time. A wrong password was turned away.
- **Screens larger than 1280x1024:** against the pretend guest of the tests only. In tablet mode every screen size
  other than 640x480 was tried against the pretend guest only.
- **QEMU as the side that listens on the tablet's socket:** against QEMU 11.1 itself while its Sound Blaster 16
  played, with no guest system in it. The relay was started before QEMU, stopped and started again three times and
  killed once, and QEMU was killed and started again under a running relay. Three seconds after each of these the
  two were connected again, and QEMU's main thread used 1 to 2 % of a processor core throughout.

The counts in the table above were taken with the relay listening. With QEMU listening, the wiring this README
shows, the real guest was tried on 15 December 2026 with a script as the viewer: Wacom's driver asked for pen reports
at each of three starts of Windows, and 50 of 50 scripted moves landed on the exact pixel (41 of them longer than
127 pixels). Taps, drags and use by hand were not repeated with it. What goes over the socket is the same either way.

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

For tablet mode the relay's throw-away user has to be let in to the socket that QEMU makes. One way, for a QEMU
that runs as root (as on Proxmox VE), is a group (a named set of users that a file can be opened up to) made for
the purpose:

    groupadd --system retro-tablet
    echo 'd /run/retro-tablet 0750 root retro-tablet' > /etc/tmpfiles.d/retro-tablet.conf
    systemd-tmpfiles --create /etc/tmpfiles.d/retro-tablet.conf

The last two lines make the folder `/run/retro-tablet`, now and at every start of the machine; only root and the
group can enter it. Give QEMU the path `/run/retro-tablet/tablet.sock` (Tablet mode, step 1), and take the `#` off
the two lines marked for tablet mode in `retro-pointer-relay.service`: they put the relay into the group and tell
it the same path. Then, each time QEMU has started and made the file anew:

    chgrp retro-tablet /run/retro-tablet/tablet.sock
    chmod 660 /run/retro-tablet/tablet.sock

Whatever starts QEMU should do that; on Proxmox VE a hook script (a script that Proxmox runs when a VM starts or
stops) can, in its `post-start` phase. The relay needs no restart for it: it gets in within a second. This
arrangement was tried with a stand-in for QEMU's socket (made by root, handed over as above, the relay restarted
under it), and then with the real guest: a script did the two lines after each of two starts of QEMU, and the relay
was connected within a second both times. When QEMU was shut down in the ordinary way it took its socket file
along (seen once); the relay then said once that there was nothing to connect to, and kept trying. Elsewhere pick
a folder, a user and a group that fit your setup.

## Tests

    python3 -m unittest discover -s tests -v

149 tests, standard library only, about two and a half minutes. They need no QEMU. One of them, the MP3 stream, is skipped when `lame`
is not installed.

| File | What it checks |
|---|---|
| `tests/test_relay.py` | The relay between a pretend viewer and a pretend display: the greeting in each protocol version, with and without a VNC password, then message by message |
| `tests/test_audio_web.py` | How the sound page pays lost time back (a longer silence, a slice said twice, a tone that must come out clean, left and right kept apart), and the web server with a stand-in sound source |
| `tests/test_audio_reader.py` | The sound reader against a pretend display that plays a known sound |
| `tests/test_measure_pointer.py` | The measurement script against a pretend guest, with and without the 127-pixel limit, alone and through the relay |
| `tests/test_tablet.py` | Tablet mode: the bytes of a pen report, the answers to the driver's questions, when the pen is used and when the mouse, the socket file, both ways of wiring the socket, and the measurement script through the relay to a pretend guest with a tablet driver |
| `tests/test_check_qemu_reconnect.py` | The check for the QEMU fault (`tools/check_qemu_reconnect.py`): the 512-byte program it gives QEMU, and the whole check against a stand-in that behaves as a healthy QEMU does, as a faulty one, and as one that does not start |
| `tests/test_docs.py` | This documentation: links inside the repository lead somewhere, the settings tables give the scripts' real defaults, the number of tests above is right, and the notice of the file that tablet mode borrows from is in the credits and in the relay, line for line |
| `tests/test_style.py` | The code style: lines of at most 100 characters, one statement per line, a description and type hints on every function |

The pretend guest (`tests/fake_vnc.py`) has a relative mouse that moves at most 127 pixels per message, which is the
effect measured on the real guest. It does not lose moves that follow each other too quickly. So the tests check that
the scripts do what they are meant to; whether that fixes a real guest is what `tools/measure_pointer.py` measures
([docs/measurements.md](docs/measurements.md)).

The pretend tablet driver (`tests/fake_tablet_guest.py`) behaves the way Wacom's Windows 95 driver was seen to: it
asks the same questions in the same order, takes a press that comes with a jump at the place the pen had before, and
can be told to drop every second or third report. Whether tablet mode works with a real driver is again a matter for
the measurements, not for these tests.

The stand-in for QEMU (`tests/fake_qemu.py`) does not run the 512-byte program and has no sound card: it answers
what the check asks, and behaves as a faulty QEMU was seen to behave when it is told to. So these tests show that
the check tells the two apart, not that any real QEMU is healthy.

The pretend display can also ask for a VNC password. A real display uses the DES cipher for that; the pretend one uses
a stand-in from the standard library, which is enough here because the relay never does that calculation: it only
passes the challenge and the answer on.

The same tests run on GitHub for every push to `main` and every pull request, on Python 3.8, 3.11, 3.13 and 3.15
(`.github/workflows/tests.yml`). The type hints of the scripts are checked there as well, with mypy in strict mode.
mypy is not part of Python's standard library, so the command above does not run it.

A second workflow (`.github/workflows/qemu-upstream.yml`) is not part of these tests. It builds QEMU from the QEMU
project's source and runs the checks for the QEMU fault on it
([docs/reporting-to-qemu.md](docs/reporting-to-qemu.md#what-was-checked-and-how)). It takes about 20 minutes and
runs when it is started by hand.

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

In tablet mode QEMU and the relay also meet on a Unix socket. Whoever can connect to the one QEMU listens on can
move the guest's pointer and press its buttons. QEMU creates that file for its own user; give write permission on it
to the relay's user or to a group made for the relay, never to everyone, and keep it in a folder that other users
cannot write to. When the relay is the side that listens, it creates the file so that only the user it runs as, and
root, can open it.

## Limits

- Tested with one guest on one QEMU version, and with pretend viewers in the tests. The numbers above may differ elsewhere.
  That guest has a 640x480 screen and no VNC password: larger screens and password sign-in were tried only as
  described under Tested with.
- The relay cannot see where the guest pointer really is: it only sends the moves in a way the guest does not lose.
  If something else moves the guest pointer, reconnect the viewer to line them up again. Two viewers moving the pointer
  at once put each other out of line. (In tablet mode every report says where the pointer is, so this should not
  arise; that was tried with the pretend guest only.)
- Viewers that connect straight to QEMU get no help from the relay. Nor do connections that sign in with TLS or SASL:
  the relay passes those through unchanged.
- The sound reader and the measurement script need a display without a VNC password.
- If the guest switches to a screen larger than 1280x1024 after a viewer has connected, the push into the corner may
  fall short: reconnect the viewer.
- Pointer and key messages are delivered in order but a little late: 35 ms for each further step of a long move, so
  about 0.2 s for a jump across a 640-pixel screen.
- Tablet mode was tried with one guest system (Windows 95), one driver (Wacom's PenPartner 2.50) and one screen size
  (640x480): with a script as the viewer for the counts above, and by hand from a touch viewer for one session ("cursor
  sync is perfect": an impression, not a count). Another driver may spread another part of the tablet over
  the screen (`SMOOTH_TABLET_AREA`) or have other habits than the two this one was found to have.
- With QEMU as the side that listens (`SMOOTH_TABLET_CONNECT`), tablet mode was tried against the pretend guest of
  the tests, against a real QEMU without a guest system, and on the real guest with scripted moves only (50 of 50
  on target). Taps, drags and use by hand were tried with the relay listening only. What goes over the socket is
  the same either way.
- The QEMU fault under [Which side listens](#which-side-listens) was seen on QEMU 11.1.3, 11.1.4 and 11.2.0-rc4,
  with the Sound Blaster 16. Older versions and other sound cards were not tried. It is not fixed here, only
  avoided. A report to the QEMU project is written and has not been sent
  ([docs/reporting-to-qemu.md](docs/reporting-to-qemu.md)). A search of QEMU's tracker and of its developers'
  mailing list on 15 December 2026 found no report of this fault, and one open report that is probably related;
  a search that finds nothing is not proof.
- In tablet mode the middle button and the wheel are not passed on, a tap takes about 0.1 s to deliver, and after a
  restart of the relay the pointer goes by the mouse until the guest system is restarted.
- Why Wacom's driver now and then acts as if a pen report had not come was not found out. With each button state
  sent twice, all 600 quick taps of the recorded runs left their dot; that is a count, not a guarantee.
- The stretching in the Background stream was checked with a tone and with recordings, not yet by ear. While it pays
  time back the sound runs a few percent slower, and music with a steady beat may be heard to drag. Sound without
  any repeating shape (noise) is left alone until a second is owed.
- The search for a slice to repeat looks at every fourth frame first, to stay quick (about 6 ms a try where looking
  at every place took about 170 ms on the machine this was tried on). A sound that changes from each frame to the
  next, such as hiss or a wave made of random values, can have a fitting slice that this search does not find. It
  is then treated like noise: nothing is repeated until a second is owed. A made-up sound of low notes with
  overtones, smooth from frame to frame as old guests' music is, was found every time.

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

- **Tablet mode** came later, from asking whether the trouble could be avoided instead of worked around. QEMU's
  built-in serial tablet with Wacom's Windows 95 driver nearly worked: right place, wrong button. A stand-in tablet
  outside QEMU worked fully, and measuring it found two habits of the driver that the relay now allows for.

The code was written with Claude, credited in the commits. My part was the problem, the testing on the real thing and
the decisions: what to build, what to keep off the network, and when a fix was not good enough. Before publication the
repository went through a separate AI code review, with every finding checked a second time. It found bugs that playing
the game had not shown; those fixes and their tests are in the history too.

## Licence

MIT, see `LICENSE`. The story of how each part came to be is in `CHANGELOG.md`. Tablet mode uses a few lines from
QEMU's `chardev/wctablet.c`, which carries the MIT licence too: its notice is in `vnc_pointer_relay.py` and in
[CREDITS.md](CREDITS.md), which says what is borrowed and what is not. The `lame` program and the driver in the guest
are other people's programs under their own terms; neither is in this repository. This repository is not part of the
QEMU project.

---

<p align="center"><sub>Built for one 1997 CD-ROM. Should work for the rest of the decade too.</sub></p>
