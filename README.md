# qemu-vnc-pointer-audio: two fixes for old guests in QEMU over VNC

- **Fix 1: the pointer.** The VNC cursor and the guest's cursor drift apart, and taps land in the wrong place.
- **Fix 2: the sound.** Your VNC viewer plays no sound from the guest.

Both are for old guest systems (Windows 95, Windows 3.1, DOS, NT 4) run in QEMU or Proxmox and used through a VNC viewer,
above all from a phone or tablet. The two fixes are independent: use either one alone, or both together.

| Problem you see | Fix | Script |
|---|---|---|
| Two pointers that do not line up; clicks and taps land short | Pointer relay | `vnc_pointer_relay.py` |
| No sound in the viewer, or you want the sound on a phone while a viewer app shows the picture | Sound reader and sound page | `qemu_vnc_audio.py`, `audio_web.py` |

Three small Python scripts, standard library only. Everything listens on the loopback address only.

| Script | What it does |
|---|---|
| `vnc_pointer_relay.py` | Sits between the viewer and QEMU's VNC display and re-sends pointer moves in small, paced steps, so every move arrives and the two pointers stay together |
| `qemu_vnc_audio.py` | Reads only the sound from a QEMU VNC display (QEMU's audio extension) and writes raw audio to standard output |
| `audio_web.py` | Serves that sound as a web page: a low-delay player, and an MP3 stream that keeps playing while another app is in front |

## Do you need this?

- **Pointer:** only if the guest uses QEMU's PS/2 mouse. If your guest has a working driver for an absolute pointing
  device (`-device usb-tablet`; Windows 2000 and later do, Windows 98 often does), use that instead: it has no drift at
  all. Windows 95, Windows 3.1, DOS and NT 4 have no such driver, and that is who this is for.
- **Sound:** only if your viewer does not play QEMU's VNC audio. Most do not; phone and tablet viewers in particular.

## Quick start

Steps 1 and 5 are for both fixes. Steps 2 and 3 are the pointer fix; step 4 is the sound fix. For the sound fix alone, skip
step 2, use display `:10` in step 1 and connect your viewer to 5910 as before.

1. **QEMU:** give the guest a second VNC display on the loopback address, with the sound device attached to it.

       -audiodev none,id=snd -device sb16,audiodev=snd -vnc 127.0.0.1:11,audiodev=snd

   (If you already have an `-audiodev`, use its id instead of adding one. Any emulated sound card works, not only `sb16`.)

2. **Pointer relay:** viewers connect to port 5910, the relay passes them on to 5911.

       python3 vnc_pointer_relay.py

3. **Viewer:** connect to `127.0.0.1:5910`, no VNC password. From another device, go through an SSH tunnel:

       ssh -L 5910:127.0.0.1:5910 you@your-qemu-host

4. **Sound page** (needs the `lame` program for the MP3 stream):

       python3 audio_web.py          # then open http://127.0.0.1:8610/

5. **In the guest:** set the pointer speed to its slowest setting, so the guest adds no acceleration of its own.

### On Proxmox VE

The same QEMU options go into the VM's `args`:

    qm set <vmid> --args '-audiodev none,id=snd -device sb16,audiodev=snd -vnc 127.0.0.1:11,audiodev=snd'

Stop and start the VM afterwards (a reboot inside the guest is not enough). The built-in web console keeps working but
does not go through the relay, so it still drifts on large moves.

## Why the pointers drift

A guest without a tablet driver gets QEMU's relative PS/2 mouse. QEMU turns each pointer position from the viewer into
"moved by dx, dy". Measured on QEMU 11 in software emulation (TCG) with a Windows 95 guest:

- One move is cut off at 127 pixels per axis. A jump of +463, -293 moved the guest pointer +127, -127.
- A move that follows another with no pause is lost. Steps of 60 pixels sent 5 ms apart mostly arrive, with one lost
  now and then; steps of up to 110 pixels sent 35 ms apart all arrived in our tests.
- Pointer acceleration in the guest adds its own error.

A mouse held in the hand rarely trips this. A tap on a touch screen is one large jump, and it trips it every time.

`vnc_pointer_relay.py` passes the VNC connection through untouched except for pointer messages, which it re-sends as
steps of at most 110 pixels, 35 ms apart, merging moves that arrive faster. When a viewer first moves the pointer, it
pushes the guest pointer into the top left corner once, so both sides start from the same place.

Settings (environment): `SMOOTH_LISTEN` (5910), `SMOOTH_TARGET` (5911), `SMOOTH_STEP` (pixels, 110), `SMOOTH_GAP`
(seconds, 0.035). The relay understands the standard client messages and QEMU's own (extended key events, audio); on a
message it does not know it stops interpreting and passes the rest through. It expects a display without VNC
authentication.

## Sound

    python3 qemu_vnc_audio.py --port 5910 --stats 10      # what is heard in 10 seconds
    python3 qemu_vnc_audio.py --port 5910 | play -t raw -r 44100 -e signed -b 16 -c 2 -      # play it with sox

The page from `audio_web.py` has two buttons:

- **Low delay** plays raw audio through the browser's Web Audio interface, about 0.1 s behind. Phone browsers tend to
  silence it when the page is not in front.
- **Background** is an ordinary MP3 stream, about 3 s behind, that keeps playing behind other apps. On a phone: start it,
  then switch to the viewer app.

Settings (environment): `RETRO_WEB_PORT` (8610), `RETRO_VNC_PORT` (5910), `RETRO_GAIN` (1), `RETRO_PREFILL` (seconds of
cushion, 3), `RETRO_MAX` (listeners, 3), `RETRO_RELAY` (path of `qemu_vnc_audio.py`).

## Troubleshooting

| What you see | What to do |
|---|---|
| Pointer still off by a little after every move | Guest pointer speed is not at its slowest setting, or the viewer connects to QEMU directly instead of to the relay |
| Pointer lands short now and then | The host is busy and moves are still being lost: raise `SMOOTH_GAP` (try 0.05) or lower `SMOOTH_STEP` |
| Pointer goes to the top left corner when you connect | Intended, once per connection: that is how the relay learns where the guest pointer is |
| `qemu_vnc_audio.py --stats` hears nothing | QEMU sends no audio while the guest plays nothing. Play a sound in the guest first. Then check that the `-vnc` option carries `audiodev=` |
| Sound distorts or clicks on loud passages | Leave `RETRO_GAIN` at 1. Old games mix quiet music under full-volume speech; any boost clips or pumps. Turn the device volume up instead |
| Sound stops when the phone switches apps | Use the **Background** button, not **Low delay** |
| Sound is seconds behind the picture | Expected in Background mode (the cushion). Low delay mode is close to the picture but needs the page in front |
| Short silences in the music | The guest pauses its sound while it loads, and the page pays that time back during quiet passages. Each one is logged as `filled N ms` |
| MP3 stream does not start | `lame` is not installed, or not at `/usr/bin/lame` |

## Tested with

| Guest | QEMU | Viewer | Pointer | Sound |
|---|---|---|---|---|
| Windows 95 (640x480, 256 colours), PS/2 mouse, Sound Blaster 16 | 11.1, TCG | touch-screen VNC viewer; phone browser | works | recordings match the source; by ear: see `CHANGELOG.md` |

Tried it with something else (Windows 3.1, 98, NT 4, DOS, another QEMU version, KVM, another viewer)? Please open an
issue with the "Tested on" template, whether it worked or not. The step and gap that work may differ on your setup, and
those numbers help the next person.

## Running as services

`systemd/` holds two example units that run the scripts as a throw-away user with network access limited to the
loopback address. Copy the scripts to `/usr/local/lib/qemu-vnc-pointer-audio/` or change the paths.

## Safety

None of these scripts has a password or encryption, and the VNC display they expect has none either. They bind to
`127.0.0.1` on purpose. Reach them from other devices through an SSH tunnel or an HTTPS reverse proxy that you trust and
that checks who is connecting. Do not change them to listen on a network address.

## Limits

- Tested with one guest on one QEMU version. The numbers above may differ elsewhere.
- The relay cannot know where the guest pointer really is: it only makes sure every move arrives. If something else
  moves the guest pointer, reconnect the viewer to line them up again.
- A viewer that connects straight to QEMU gets no help from the relay.

## Licence

MIT, see `LICENSE`. The story of how each part came to be is in `CHANGELOG.md`.
