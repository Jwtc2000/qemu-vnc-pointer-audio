# qemu-vnc-pointer-audio

Three small Python scripts (standard library only) for using an old guest system, such as Windows 95, in QEMU through a
VNC viewer that was not made for it: a phone or tablet viewer with touch input and no sound.

| Script | What it does |
|---|---|
| `vnc_pointer_relay.py` | Sits between the viewer and QEMU's VNC display and re-sends pointer moves in small, paced steps, so the viewer's pointer and the guest's pointer stay together |
| `qemu_vnc_audio.py` | Reads only the sound from a QEMU VNC display (QEMU's audio extension) and writes raw audio to standard output |
| `audio_web.py` | Serves that sound as a web page with a low-delay player and an MP3 stream that keeps playing while another app is in front |

Everything listens on the loopback address only. How you reach it from another device (an SSH tunnel, a reverse proxy you
trust) is up to you; none of these scripts has a password or encryption of its own, so do not put them on a network as they are.

## The pointer problem

A guest without a tablet driver gets QEMU's relative PS/2 mouse. QEMU turns each pointer position from the viewer into
"moved by dx, dy". Measured on QEMU 11 in software emulation (TCG) with a Windows 95 guest:

- One move is cut off at 127 pixels per axis. A jump of +463, -293 moved the guest pointer +127, -127.
- A move that follows another with no pause is lost. Steps of 60 pixels sent 5 ms apart mostly arrive, with one lost
  now and then; steps of up to 110 pixels sent 35 ms apart all arrived in our tests.
- Pointer acceleration in the guest adds its own error: set the guest's pointer speed to its slowest setting.

A mouse held in the hand rarely trips this. A tap on a touch screen is one large jump, and it trips it every time.

`vnc_pointer_relay.py` passes the VNC connection through untouched except for pointer messages, which it re-sends as
steps of at most 110 pixels, 35 ms apart, merging moves that arrive faster. When a viewer first moves the pointer, it
pushes the guest pointer into the top left corner once, so both sides start from the same place.

    # QEMU: put the display on a second port, loopback only
    -vnc 127.0.0.1:11
    # relay: viewers connect to 5910, the relay connects to 5911
    SMOOTH_LISTEN=5910 SMOOTH_TARGET=5911 python3 vnc_pointer_relay.py

Settings (environment): `SMOOTH_LISTEN`, `SMOOTH_TARGET`, `SMOOTH_STEP` (pixels, default 110), `SMOOTH_GAP` (seconds,
default 0.035). The relay understands the standard client messages and QEMU's own (extended key events, audio); on a
message it does not know it stops interpreting and passes the rest through. It expects a display without VNC
authentication.

## Sound

QEMU can send the guest's sound to a VNC client, but few viewers ask for it. Give the display an audio device:

    -audiodev none,id=snd -device sb16,audiodev=snd -vnc 127.0.0.1:10,audiodev=snd

(With the pointer relay in use, put this display on `:11` instead; the audio scripts then read through the relay on 5910.)

Then:

    python3 qemu_vnc_audio.py --port 5910 --stats 10      # what is heard in 10 seconds
    python3 qemu_vnc_audio.py --port 5910 | play -t raw -r 44100 -e signed -b 16 -c 2 -      # with sox

`audio_web.py` (needs the `lame` program for the MP3 stream) serves a page on `127.0.0.1:8610`:

- **Low delay** plays raw audio through the browser's Web Audio interface, about 0.1 s behind. Phone browsers tend to
  silence it when the page is not in front.
- **Background** is an ordinary MP3 stream, a few seconds behind, that keeps playing behind other apps.

Things learned the hard way, all handled in the script:

- Do not boost the volume. A game's quiet music sits under full-volume speech; any boost clips or pumps.
- An emulated guest pauses its sound while it loads (0.2 to 1 s at a time in our case) and then carries on where it
  stopped, so the stream runs late for good. Sending it as it comes empties the player's buffer; filling each pause
  with silence at once cuts holes into speech. The script starts the MP3 stream with a few seconds of silence as a
  cushion and pays the lost time back only while the sound is quiet, with a fade.
- QEMU sends no audio at all while the guest plays nothing.

Settings (environment): `RETRO_WEB_PORT` (8610), `RETRO_VNC_PORT` (5910), `RETRO_GAIN` (1), `RETRO_PREFILL` (seconds of
cushion, 3), `RETRO_MAX` (listeners, 3), `RETRO_RELAY` (path of `qemu_vnc_audio.py`).

## Running as services

`systemd/` holds two example units that run the scripts as a throw-away user with network access limited to the
loopback address. Copy the scripts to `/usr/local/lib/qemu-vnc-pointer-audio/` or change the paths.

## Limits

- Tested with one guest (Windows 95, 640x480) on one QEMU version. The numbers above may differ elsewhere.
- The relay does not fix a viewer that connects straight to QEMU, and it cannot know where the guest pointer really is:
  it only makes sure every move arrives.
- No authentication or encryption anywhere. Loopback only, by design.

## Licence

MIT, see `LICENSE`.
