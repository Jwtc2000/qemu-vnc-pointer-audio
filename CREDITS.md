# Credits: what is borrowed, and what is this repository's own

This page is mostly about [tablet mode](README.md#tablet-mode) of `vnc_pointer_relay.py`, the one part of this
repository that carries other people's work. It says plainly which parts those are. One known technique that the
sound page uses is named [further down](#a-known-technique-in-the-sound-page).

## In short

| Part | Whose it is |
|---|---|
| The idea: give an old guest a Wacom tablet on its serial port, so that it learns where the pointer is | QEMU's. QEMU has had such a tablet built in since 2017 (`-chardev wctablet`) |
| The driver inside the guest | Wacom's. It is not part of this repository |
| The way a tablet and its driver talk to each other ("protocol IV") | Wacom's |
| What the relay's tablet answers to the driver's questions, how it cuts the driver's bytes into commands, and how it puts a position into a pen report | Taken from, or written after, QEMU's source file `chardev/wctablet.c` (MIT licence, notice below) |
| A tablet that runs outside QEMU, inside the relay, and everything listed under "This repository's own" | This repository's |

## Borrowed

### The idea, and seven small pieces, from QEMU

QEMU's own emulation of a Wacom PenPartner serial tablet is
[`chardev/wctablet.c`](https://gitlab.com/qemu-project/qemu/-/blob/master/chardev/wctablet.c), written by Anatoli
Huseu1 and Gerd Hoffmann. The relay's tablet is a separate program, in another language, that does the same job from
outside QEMU. These pieces of `vnc_pointer_relay.py` come from that file:

| In `vnc_pointer_relay.py` | What it is | How it was taken |
|---|---|---|
| `TABLET_MODEL` | The text a PenPartner answers when asked for its model: `~#CT-0045R,V1.3-5,` | Copied |
| `TABLET_LINE` | The text it answers when asked for its line settings: `96,N,8,0` | Copied |
| `COMMAND_MAX` | The longest command the tablet waits for, 60 bytes | The number is copied |
| `answer_to_ts()` | The seven bytes it answers to the command `TS`: three lines of arithmetic | Carried over from C to Python |
| `Tablet.heard()` | How the driver's bytes are cut into commands: `@` and line ends at the start are skipped, `~#` stands alone and is answered with the model, anything else runs to the end of its line | Follows that file |
| `Tablet.command()` | Which of the driver's commands the tablet acts on (`RE`, `TS`, `ST`, `SP`), ignoring the rest | Follows that file |
| `pen_report()`, its six position bytes | The start byte of a report, and each position split over three bytes (2 + 7 + 7 bits). That is the protocol's layout; QEMU's file writes it the same way | Follows that file. The button and pressure bits of a report are not in QEMU's file |

The tests repeat the model text and one `TS` answer (`tests/fake_tablet_guest.py`, `tests/test_tablet.py`).

That file carries its own licence notice, the MIT licence, which is also this repository's licence. The MIT licence
asks that the notice travels with what was taken. So it is in `vnc_pointer_relay.py` itself, where those pieces
begin, so that a copy of that one file alone still carries it, and here in full:

```
QEMU Wacom Penpartner serial tablet emulation

Copyright (c) 2016 Anatoli Huseu1
Copyright (c) 2016,17 Gerd Hoffmann

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to
deal in the Software without restriction, including without limitation
the rights to use, copy, modify, merge, publish, distribute, sublicense,
and/or sell copies of the Software, and to permit persons to whom the
Software is furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in
all copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL
THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN
THE SOFTWARE.
```

QEMU as a whole is under the GNU General Public License, version 2. Its `LICENSE` file says that parts of it have
their own licences and that each source file says which. This file's own notice is the one above, and nothing else
of QEMU's was used.

Checked on 14 December 2026 against QEMU's file as it stood on its `master` and `stable-11.1` branches (the two were
the same): the notice word for word, and the relay's tablet code against that file line by line. Not taken from it:
its longer text about the tablet's settings (the relay sends none), its sums for turning a screen position into
tablet units, and the way it reports a pressed button.

### The driver, from Wacom

Tablet mode needs a driver in the guest that understands a Wacom serial tablet. The one tried is Wacom's own driver
for the PenPartner on Windows 95, version 2.50. It is Wacom's software under Wacom's terms, it is not in this
repository, and you have to get it yourself.

### Read, not copied: the Linux kernel's driver

To learn where each part of a pen report sits in its seven bytes, two programs that handle such reports were read:
the QEMU file above, and the Linux kernel's driver for these tablets, `drivers/input/tablet/wacom_serial4.c`. That
driver is under the GNU General Public License (version 2 or later), which does not allow its code in a repository
under the MIT licence. None of it is here. The kernel's driver reads pen reports; the relay writes them. The button
and pressure bits of `pen_report()` in the relay, and the report reader in `tests/fake_tablet_guest.py` (a table of
where each part of a report sits), were written for this repository from the layout alone.

Both programs name the linuxwacom project's page on Wacom's serial protocol IV as their reference. That page was not
read for this work.

### A known technique in the sound page

The Background stream of `audio_web.py` pays lost time back by playing a short slice of the sound twice, at a place
where the slice fits the sound that follows (`Pacer.repeat()`). Stretching sound by overlapping pieces where the
waveforms are alike is a standard technique, known in the literature as waveform-similarity overlap-add (WSOLA). It
is not this repository's invention.

The code is: it was written for this repository from that general idea alone. No paper and no other program was read
or used for it, so there is no notice to carry.

## This repository's own

- **A tablet outside QEMU.** The relay plays the tablet itself, on a Unix socket that QEMU uses as the guest's
  serial port. It needs no change to QEMU.
- **Going back to the mouse.** Until the guest's driver asks for pen reports, after it stops them, and when the guest
  stops reading its serial port, pointer messages go to the mouse in paced steps as before.
- **Waiting for the guest.** A report is sent only when the guest has read the one before it.
- **Two rules found by measuring Wacom's Windows 95 driver** (see [docs/measurements.md](docs/measurements.md#tablet-mode)):
  the pen is shown at a new place before a button changes there, because the driver takes a press that comes with a
  jump at the old place; and every state that a press or release depends on is sent twice, because the driver now
  and then acts as if a report had not come.
- **The part of the tablet that driver spreads over the screen**, measured on the real guest, and a way to measure
  it on another one (`tools/measure_pointer.py --tablet-area`).
- **The tests**, with a pretend driver that behaves the way the real one was seen to behave.
- **A check for a fault in QEMU** that tablet mode ran into (`tools/check_qemu_reconnect.py`), and the 512-byte
  program it starts QEMU with. The program is written for this check from the published port numbers and commands
  of the PC and the Sound Blaster 16; no code was taken from anywhere. The fault is QEMU's. What is this
  repository's is noticing it, ways to show it, and a wiring that avoids it; it is not fixed here, and the
  account of its cause in [docs/measurements.md](docs/measurements.md#a-qemu-fault-met-in-tablet-mode) is a reading
  of QEMU's source and three tests of that reading, not a finding of the QEMU project.
- **The two shell scripts that show the same fault** (`tools/qemu_fault_repro.sh`, `tools/qemu_report_steps.sh`),
  the workflow that builds QEMU from its source to run them, and **the text of the report to the QEMU project**
  ([docs/qemu-bug-report.md](docs/qemu-bug-report.md)). Three things in that report are not this repository's: its
  headings and its last line are the QEMU project's form for bug reports, which the project asks reporters to use;
  the three lines of QEMU's `io/task.c` that it quotes to show where one line was added for an experiment are
  QEMU's (GNU Lesser General Public License, version 2.1 or later); and the two earlier reports it points to as
  possibly related are other people's work, named there. The report was drafted with an AI assistant, which its
  first line says, as the QEMU project requires.
- **In the sound page:** when to stretch and when to make a silence longer instead, and doing it on a live stream one
  chunk at a time. The stretching itself is the known technique named above.

## What is not claimed

- Not the first serial tablet for old guests: QEMU's is, by nine years.
- Not a better tablet than QEMU's in general. With the one driver tried here, QEMU's own tablet gave the right
  positions and the button the wrong way round; that is one driver on one guest, and other drivers may get on with it.
- Not that nothing like it exists. A search of GitHub for a stand-alone emulator of a Wacom serial tablet found none
  in December 2026. That is a search that found nothing, not proof.
- Tried with one guest system, one driver and one screen size. See the README's [Limits](README.md#limits).

## Names

QEMU, Wacom, PenPartner and Windows 95 are named to say what this works with. This repository is not part of the
QEMU project and has nothing to do with Wacom or Microsoft; those names belong to their owners.

This page is a careful account, not legal advice.
