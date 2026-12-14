# Measurements

What `tools/measure_pointer.py` measured on one guest, how it measured it, and what the numbers do and do not show.
The short version is in the [README](../README.md#why-the-pointers-drift), and the terms are explained there under
[Words used here](../README.md#words-used-here).

**In short.** Sent straight to QEMU, a pointer move longer than 127 pixels stopped after 127, and a tap turned into a
short drag. Through the relay, 30 of 30 moves, 30 of 30 taps and 29 of 30 drags did what was asked. For steps of up to
127 pixels, what decided whether a move arrived was the pause between its steps, not their size.

- [Set-up](#set-up)
- [Method](#method)
- [Results](#results): [plain moves](#plain-moves), [taps and drags](#taps-and-drags), [step and gap](#step-and-gap)
- [What this shows, and what it does not](#what-this-shows-and-what-it-does-not)
- [Repeat it on your own guest](#repeat-it-on-your-own-guest)
- [The readings files](#the-readings-files)

## Set-up

| | |
|---|---|
| Guest | Windows 95, 640x480 in 256 colours, PS/2 mouse, pointer speed at its slowest setting |
| QEMU | 11, software emulation (TCG) |
| Host | The guest ran on two host CPU cores held at 1.4 GHz, well below their usual 3.5 GHz (see below) |
| Relay | `vnc_pointer_relay.py` with its default settings: steps of at most 110 pixels, 35 ms apart |
| Date | 13 December 2026 |
| Runs | one of each line in the tables below, 30 moves each |
| Readings | [`measurements/`](../measurements/), one line per move |

**The host was slowed on purpose.** This Windows 95 guest can stop at start-up with a "Windows protection error" when
the emulated processor runs too fast. So whenever it runs, the two host CPU cores it is tied to are held at their
lowest speed: 1.4 GHz in place of 3.5 GHz (on Linux, through the cores' `scaling_max_freq`). Every reading on this page
was taken that way.

That matters for the numbers. In software emulation the guest runs as fast as the host lets it, and the lost moves are
a matter of timing. On a host at full speed the gap that works may be shorter or longer. That was not tried.

## Method

The script is a VNC client. It connects to a display without a password (QEMU's own, or the relay in front of it), sends
pointer events, and reads the picture back over the same connection to see what the guest did with them.

**The moves.** A fixed list of start and target points from a small pseudo-random generator with a fixed seed, so every
run sends the same moves. On this 640x480 screen: 30 moves, 6 of at most 127 pixels and 24 longer, kept away from the
edges so that the whole arrow stays in the picture. The length of a move here means the larger of its two axis
distances.

**One plain move.**

1. The guest pointer is pushed into the top left corner: one jump towards the far corner, then a whole screen back in
   slow, small steps (40 pixels, 80 ms apart). That ends in the corner wherever the pointer was before. From there it is
   walked to the start point in the same small steps.
2. Its real place is read from the picture. The script looks for the standard arrow (black outline, white inside, its
   first ten rows from the tip down) and accepts a reading only when exactly one such shape is in the picture and two
   readings in a row agree.
3. The move to the target is sent: as one VNC event, or split into steps with `--step` and `--gap`.
4. The landing place is read the same way, once it has stopped changing.

The error is the landing place minus where the pointer should be (the start as read, plus the move as asked), per axis,
in pixels. "On target" means an error of 0 on both axes. A move whose start or landing cannot be read with certainty is
reported as unread and left out of the summary. None was unread in the runs here, and in all 420 plain moves the
pointer was read at exactly the start point it had been walked to.

In this plain mode the script presses no button and no key.

**Taps and drags** (`--mode tap`, `--mode drag`) press the left button, so they need somewhere harmless that shows where
the button went down and came up: a paint program in the guest (here Paint, pencil tool, black on white), with `--area`
set to a rectangle of the screen well inside its white canvas. Every press happens inside that rectangle. For each one:

1. The right button is clicked once in the middle of the area. It draws white on white, and makes the guest let go of a
   left button it may still believe held.
2. The pointer is pushed into the corner and the picture is read.
3. The pointer is walked to the start point and the tap or drag is sent.
   - A tap is sent the way a touch viewer sends it: one event with the button down at the target, away from where the
     pointer was, and 0.1 s later one with it up.
   - A drag is a press at the start, one event at the target with the button held, and a release.
4. The pointer is pushed into the corner again and the picture is read again. The pixels inside the area that are black
   now and were not before are the mark.

For a tap, the mark's pixel nearest the target is taken as the press, its distance from the target is the error, and
the mark counts as a dot when all of it lies within 2 pixels of that pixel. For a drag, the mark's pixel nearest the
start is taken as the press and the one nearest the target as the release. The canvas was cleared between runs, because
a mark drawn over an older one adds no new pixels.

## Results

### Plain moves

| How the moves were sent | On target | Mean error | Largest error |
|---|---|---|---|
| Straight to QEMU, one VNC event per move (no relay) | 6 of 30 | 157 px | 340 px |
| Through `vnc_pointer_relay.py` (110 px, 35 ms) | 30 of 30 | 0 | 0 |

Without the relay the 6 moves that landed were the 6 short ones. In all 24 longer moves each axis moved exactly as far
as asked up to 127 pixels and no further (asked -439, +102: moved -127, +102).

### Taps and drags

30 of each, with their own list of 30 start and target points inside the paint program's canvas
(`--area 90,70,590,330`; 7 of the 30 at most 127 pixels apart):

| | Straight to QEMU | Through the relay |
|---|---|---|
| Taps that left a dot at the target | 0 of 30 | 30 of 30 |
| Drags that began and ended where asked (within 1 px) | 7 of 30 | 29 of 30 |

Without the relay every tap drew a line instead of a dot: the guest took the button as down from where the pointer was
and dragged towards the target, stopping after 127 pixels. Even a tap 24 pixels away became a 24-pixel drag. So a tap
without the relay is not only misplaced, it is a short drag from the wrong place. Drags began in the right place and
stopped short of the target, by as much as 301 pixels.

Through the relay the one drag that missed ended 2 pixels short of its target. That may be the paint program not
drawing the last pixels of the stroke: this reading cannot tell the two apart.

### Step and gap

The 30 plain moves again, this time split into steps by the script itself and sent straight to QEMU, to see where it
stops working. The step is the furthest one event moves the pointer; the gap is the pause between events. Moves on
target out of 30:

| Step | no gap | 5 ms | 15 ms | 35 ms |
|---|---|---|---|---|
| 60 px | 1 | 20 | 29 | 30 |
| 110 px | 5 | 27 | 30 | 30 |
| 127 px | 6 | 29 | 30 | 30 |

## What this shows, and what it does not

- **The gap matters more than the step size.** With no gap only the first step arrived, in every one of the 78 moves
  that needed more than one step. With 60-pixel steps 5 ms apart, 10 of the 30 moves came up exactly one step short (10
  steps lost of 153 sent). At 35 ms everything arrived, at every step size. The relay's 35 ms is about twice the
  shortest gap at which nothing was lost here (15 ms, for the two larger steps).
- **Smaller steps are not safer.** A move needs more of them, and each one is another chance to lose one. Every error in
  these runs equals one or more whole steps of that move going missing.
- **Each cell is one run of 30 moves on one guest on one machine.** A cell that says 30 means no loss was seen in 30
  moves, not that none can happen. On a faster or slower machine the gap that works may differ, and this machine was
  slowed on purpose (see Set-up).
- **The effect was measured, not its cause.** Where the rest of a large move is lost (the emulated keyboard controller
  or the guest's mouse driver) was not determined; see the README.
- **Not measured:** other guest systems, other QEMU versions, hardware virtualisation (KVM), the right and middle
  buttons, the wheel, double clicks, and a hand on a touch screen. By hand the pointer was "much better" with the relay,
  which is an impression, not a reading.

## Repeat it on your own guest

```sh
python3 tools/measure_pointer.py --port 5911                          # straight to QEMU
python3 tools/measure_pointer.py --port 5910                          # through the relay
python3 tools/measure_pointer.py --port 5911 --step 110 --gap 0.015   # try another step and gap
python3 tools/measure_pointer.py --port 5910 --mode tap  --area 90,70,590,330    # presses the button
python3 tools/measure_pointer.py --port 5910 --mode drag --area 90,70,590,330    # presses the button
```

The plain mode needs a guest that draws the standard arrow pointer into the picture, the guest's pointer acceleration
off, and nobody else using the guest meanwhile. A run of 30 moves takes a few minutes.

The tap and drag modes press the left button, so read the notes at the top of the script first. They need a paint
program open in front in the guest, a tool that draws thin black marks on white, `--area` set to a rectangle of the
screen well inside the white canvas, and the canvas cleared between runs.

If you try another guest, please send the summary lines (the ones that start with `#`) with and without the relay
through the "Tested on" issue template.

## The readings files

Tab-separated text in [`measurements/`](../measurements/). Each run starts with a line that says what was sent, then
has a header line, one line per move, and summary lines. Lines that start with `#` are the script's own comments. The
first line of each run is shorter than what the script prints today: the port is left out, and in the plain-moves file
the mode, which the script did not have yet.

| File | Runs |
|---|---|
| `2026-12-13-windows95-qemu11.tsv` | Plain moves: `direct`, `relay`, and the twelve step and gap trials (`step60_gap0.005` and so on) |
| `2026-12-13-windows95-qemu11-taps-drags.tsv` | Taps and drags, each `direct` and `relay` |

Columns for plain moves: the label, the number of the move, the start and target asked for, the length of the move,
where the pointer was read before and after (`found_start`, `landed`), and the error per axis.

Columns for taps and drags: the label, the mode, the number, the start and target asked for, the length, the number of
new black pixels (`mark_pixels`), where the mark says the button went down and came up, and the two errors. For a tap
the release columns are empty and the last column holds a remark when the mark is a line (`mark is 127 wide`).
