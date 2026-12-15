# Measurements

What `tools/measure_pointer.py` measured on one guest, how it measured it, and what the numbers do and do not show.
The short version is in the [README](../README.md#why-the-pointers-drift), and the terms are explained there under
[Words used here](../README.md#words-used-here).

**In short.** Sent straight to QEMU, a pointer move longer than 127 pixels stopped after 127, and a tap turned into a
short drag. Through the relay, 30 of 30 moves, 30 of 30 taps and 29 of 30 drags did what was asked. For steps of up to
127 pixels, what decided whether a move arrived was the pause between its steps, not their size. In the relay's
optional tablet mode the same held without steps: 60 of 60 moves, 30 of 30 taps, 29 of 30 drags, 600 of 600 quick taps.

- [Set-up](#set-up)
- [Method](#method)
- [Results](#results): [plain moves](#plain-moves), [taps and drags](#taps-and-drags), [step and gap](#step-and-gap)
- [Tablet mode](#tablet-mode): [results](#results-in-tablet-mode), [the part of the tablet](#the-part-of-the-tablet),
  [two habits of the driver](#two-habits-of-the-driver)
- [A QEMU fault met in tablet mode](#a-qemu-fault-met-in-tablet-mode)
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
a mark drawn over an older one adds no new pixels. It is not cleared within a run, so a drag that ends on the line of
an earlier drag reads as ending short (this happened: see the results).

**Quick taps** (`--mode quick`) are a faster check for a setup where taps already land in the right place: do they
all arrive? The pointer is parked near the bottom right corner and the picture is read. Then the taps follow one
after the other: one event with the button down at a new place, `--hold` seconds later one with it up, `--every`
seconds later the next. Each tap has its own point on a grid 20 pixels apart inside `--area`, more than 100 pixels
from the tap before and never within 32 pixels of where the pointer is parked, which would cover the dot. When the
picture has stopped changing, each point either has turned black or has not, and every
other pixel of the area that turned black is counted. There is no walk into the corner between taps, so this says
nothing about a setup in which the pointers drift.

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

Through the relay one drag read as ending 2 pixels short of its target, and another 1 pixel short, which still counts.
Most likely neither fell short. Both end where the line of an earlier drag of the same run passes, and the script only
sees pixels that newly turned black. The same two drags read the same way in tablet mode, and there the picture was
looked at: the end pixels are black ([Tablet mode](#tablet-mode)). For this run the picture was not kept, so here it
stays "most likely".

### Step and gap

The 30 plain moves again, this time split into steps by the script itself and sent straight to QEMU, to see where it
stops working. The step is the furthest one event moves the pointer; the gap is the pause between events. Moves on
target out of 30:

| Step | no gap | 5 ms | 15 ms | 35 ms |
|---|---|---|---|---|
| 60 px | 1 | 20 | 29 | 30 |
| 110 px | 5 | 27 | 30 | 30 |
| 127 px | 6 | 29 | 30 | 30 |

## Tablet mode

The relay's optional [tablet mode](../README.md#tablet-mode), measured on the same guest the same evening.

| | |
|---|---|
| Guest | As in Set-up, plus Wacom's PenPartner driver for Windows 95, version 2.50, with the tablet on COM1 |
| QEMU | As in Set-up, plus a serial port connected to the relay's socket (`-chardev socket,...,reconnect-ms=1000 -serial chardev:...`). That is the wiring later found to run into [a fault in QEMU](#a-qemu-fault-met-in-tablet-mode); the README now shows the other one. Which side opens the socket changes nothing in what is sent over it |
| Relay | `vnc_pointer_relay.py` with `SMOOTH_TABLET` set and its other settings at their defaults: pen reports 20 ms apart, each button state twice, the part of the tablet given below |
| Viewer | The script only. A hand on a touch screen was tried afterwards, for one session: an impression, not a count |
| Runs | One of each line in the table below |
| Readings | [`measurements/2026-12-13-windows95-qemu11-tablet.tsv`](../measurements/2026-12-13-windows95-qemu11-tablet.tsv) |

### Results in tablet mode

| | Relay, mouse steps | Relay, tablet mode |
|---|---|---|
| Pointer moves that landed on target | 30 of 30 | 60 of 60 |
| Taps that left a dot at the target | 30 of 30 | 30 of 30 |
| Drags that began and ended where asked (within 1 px) | 29 of 30 | 29 of 30 |
| Quick taps that left their dot | 350 of 350 | 600 of 600 |

- **Moves.** Every one of the 60 landed on the pixel asked for, the 47 longer than 127 pixels included. Each was one
  jump: the mouse was not moved at all.
- **Drags.** The script's count is 29 of 30: drag 15 read as ending 2 pixels short and drag 30 as ending 1 pixel
  short, exactly as in the mouse-steps run. Afterwards the picture was read once more. All four last pixels of both
  lines are black, and in both cases an earlier drag's line (drags 10 and 26) passes within a pixel of the end. So
  both drags most likely ended where asked, and the script could not see it because those pixels were black already.
- **Quick taps.** Five runs in tablet mode: 100 taps held 0.1 s and 0.3 s apart (twice), 100 held 0.02 s and 0.1 s
  apart, and 150 held 0.005 s and 0.05 s apart (twice). Every tap left its dot and no other pixel of the area turned
  black. The mouse-steps column is three such runs (100, 100 and 150 taps) taken with the same relay right after it
  was restarted, when the guest's driver had not yet asked for pen reports again.
- **Also tried, once each, with nothing kept but the picture:** the button held for 5 seconds and then dragged in 70
  small steps drew one line from the start pixel to the end pixel; a right click on a colour in Paint set the
  background colour, as a right click does; inside the game the pointer was read at 10 of 10 places asked for, six
  taps on its on-screen keyboard typed the six letters, and six more on its back key erased them. A double click on
  the game's icon started it at the second try; the first came just as another window opened, and whether that is
  why it did nothing was not looked into.

So in these runs tablet mode was as accurate as the mouse steps, not more. What it changes is that a move is one
report instead of a walk in steps, and that the relay no longer depends on knowing where the guest's pointer is.

### The part of the tablet

A tablet reports the pen's place in its own units, and the guest's driver decides which part of the tablet covers the
screen. The relay has to know that part (`SMOOTH_TABLET_AREA`) to turn a pixel into a place on the tablet.

- **First value:** from two earlier trials with a stand-in tablet: `167.8,162.3,4873.9,3613.4`. With it, 26 of 30
  moves landed on target and 4 landed one pixel too high. All four had a target in the top 55 rows of the screen.
  (Run `tablet-first-area` in the readings file.)
- **Second value:** every reading taken up to then, 76 per axis, fits a driver that cuts the pen's place down to a whole
  pixel when the area is `167.9,166.1,4872.9,3613.0`. The ranges that fit all of them are narrow: the top edge
  between 165.95 and 166.25, the left edge between 165.5 and 169.75.
- **With the second value:** 60 of 60 moves on target. It is the relay's default.

`--tablet-area` does a simpler sum for another driver: it fits a straight line through where the moves landed and
prints the area that would have put them on target. For the first run above it printed `167.8,163.9,4873.9,3612.4`.

### Two habits of the driver

Both were found on Wacom's Windows 95 driver 2.50, and both are why the relay sends more than one report for a tap.

**A press that comes with a jump is taken at the old place.** When one report says "the pen is now there, and its tip
is down", the driver presses at the place the pen had before. So the relay first reports the pen at the new place
with the buttons as they were, and then with the buttons as they are now. This was seen in the first trials with the
stand-in tablet; no readings of it were kept.

**Now and then a report has no effect.** The first build sent three reports for a tap, each once and at least 12 ms
after the one before, and 5 quick taps of 550 left no dot. Never a dot in a wrong place, never a line. To find out why, a one-off script took the relay's
place on the serial socket and sent taps with different pauses between the report that shows the pen at the new place
and the report that presses it:

| Pause before the press | Taps that left no dot |
|---|---|
| 4 ms | 27 of 100 |
| 8 ms | 5 of 100 |
| 12 ms | 1 of 200 |
| 16 ms | 2 of 400 |
| 20 ms | 0 of 700 |
| 30 ms | 0 of 700, and one stray line: most likely a release that had no effect |
| 50 ms | 0 of 100 |

(In the larger runs at 16, 20 and 30 ms, 300 taps each, the release followed the press after the same pause.)

So a report that follows another closely is more likely to be lost, and a longer pause makes it rare, not impossible.
A real tablet sends its report again and again, many times a second, so one lost report never mattered to this
driver. The relay now does a little of the same: each state that a press or release depends on goes out twice, 20 ms
apart. Sent that way by the one-off script, 1,500 taps left 1,500 dots and no other mark (300 with 12 ms between
reports, 900 with 20 ms, 300 with 30 ms).

Two other ideas were tried and dropped. Sending the press three times in one go lost no tap but drew stray lines.
Padding each report with filler bytes, to make the guest read more slowly, lost nearly every tap.

That one-off script, the 550 taps of the first build and the pauses in the table are not in the readings file: they
were counted by a script that is not in this repository, and only its totals were kept. The quick taps in the
results table above are the recorded check of the finished relay.

Where the reports are lost (QEMU's emulated serial port, Windows, or the driver) was not found out.

## A QEMU fault met in tablet mode

Not a measurement of the pointer, but met while taking them, and the reason the relay can be the side that connects
to the tablet's socket ([README](../README.md#which-side-listens)). It was first seen on one build of QEMU 11.1
(11.1.3, as a distribution packages it), on 14 and 15 December 2026, and the first parts below are from that build.
What was then seen on QEMU built from the QEMU project's own source is under
[On QEMU built from its own source](#on-qemu-built-from-its-own-source).

### What happened

The guest was wired as in the table above: the relay listened on the socket, and QEMU connected to it and was told to
connect again whenever the connection ended (`reconnect-ms=1000`). The relay was restarted while the guest's game
played music. Windows stood still at once: the picture stayed as it was, and keys and pointer did nothing. QEMU
itself was still running and answered its monitor.

| | Healthy | After the relay's restart |
|---|---|---|
| QEMU's main thread, the part that looks after its devices and connections | 1 to 3 % of a processor core | 99.9 % |
| How often that thread asked the system "is there anything for me?" (`strace`, two seconds each) | about 146 times a second, and every second time it waited, 9 to 13 ms | about 9,760 times a second, never waiting |
| The tablet's serial line as QEMU's monitor shows it (`info chardev`) | connected | `disconnected:`, although the relay had taken QEMU's new connection |

Pausing the guest and letting it go on changed nothing: the main thread stayed at 99.9 % with the guest paused. A
reset of the guest (`system_reset`) ended it within two seconds, and so did stopping QEMU and starting it again.

### When it happens

| On the real guest | Tries | Result |
|---|---|---|
| Relay restarted while the game played music | 2 | Windows stood still, both times |
| Relay restarted while Windows sat silent at its desktop | 2 | Nothing: QEMU connected again |

The first of the two tries with music came with other changes at the same moment (a snapshot, and a restart of the
sound page); the second was the relay's restart and nothing else.

To leave Windows and the relay out, `tools/check_qemu_reconnect.py` starts a QEMU with no guest system: its disk
holds a 512-byte program that makes the Sound Blaster 16 play a block of memory over and over (or leaves the card
alone), sends one letter out of the serial port and halts. The script is the other end of the serial socket. It
hangs up, comes back or stays away, and four seconds later reads QEMU's state. Three runs gave the same picture;
where the main thread's share differed between them, the table has the range:

| QEMU is told to | Sound | The other end | Serial line afterwards | Main thread |
|---|---|---|---|---|
| connect, and connect again | no | restarted | connected | 0 % |
| connect, and connect again | yes | restarted | **not connected** | **100 %** |
| connect, and connect again | yes | gone | not connected | **100 %** |
| connect once | yes | gone | not connected | 1 to 2 % |
| listen | yes | restarted | connected | 1 to 2 % |

So it takes three things together: a QEMU that connects and is told to connect again, a sound card that is playing,
and the other end going away. An earlier form of the same check, the evening before, gave the same picture.

### Why, as far as QEMU's source goes

This part began as a reading of QEMU's source that fits every row above. On 15 December 2026 its last two points
were put to three tests on QEMU built from source, and all three agree with them (next part). The first two points
are still a reading of the source only, and none of it is a finding of the QEMU project.

- While the Sound Blaster plays, the part of QEMU that moves its sound data (`hw/dma/i8257.c`) keeps asking QEMU's
  main loop to call it again "when idle".
- The main loop counts such a waiting call as work that is ready each time it looks (`util/async.c`), so the things
  it only does when nothing is ready never get their turn.
- QEMU makes some of its connections in the background, with a helper thread. How such a connection went comes
  back to the main loop as one of those things (`io/task.c`). So it is not collected: the helper has finished, and
  QEMU does not take note of how it went.
- And because something is now always waiting to be collected, the main loop no longer pauses between its rounds.
  That is the processor core kept busy.

Why a QEMU that listens is spared was not read in the source (`io/net-listener.c`); that it is spared is what the
table shows.

### On QEMU built from its own source

A fault seen on one distribution's build could be that distribution's own. So on 15 December 2026 QEMU was built
from the QEMU project's source at two points: version 11.1.4, the newest release that day (commit `d82d1839`), and
11.2.0-rc4, the head of its master branch that day (commit `20c0565d`). The builds and every run below are the workflow
[`qemu-upstream.yml`](../.github/workflows/qemu-upstream.yml), on a machine that GitHub provides (Ubuntu 24.04, two
processors). Both builds have the fault.

Two scripts were run on each. In the first, a 512-byte guest program plays the sound, as in the check above
(`tools/qemu_fault_repro.sh`). In the second there is no guest program: the sound card is set playing from QEMU's
monitor, which is how the report to the QEMU project does it (`tools/qemu_report_steps.sh`, which runs that
report's steps as its page gives them). "Fault" means: not connected again, or not finished, when the script
looked some seconds later, and the main thread at 99 to 101 % of a processor core. "Healthy" means: connected or finished, and the main thread at 0 to 1 %.

| Case | Sound | Runs on each build | 11.1.4 | 11.2.0-rc4 |
|---|---|---|---|---|
| QEMU connects and is told to connect again; the other end goes away and comes back | yes | 3 with the guest program, 3 from the monitor | fault, 6 of 6 | fault, 6 of 6 |
| The same | no | 3 and 3 | healthy, 6 of 6 | healthy, 6 of 6 |
| QEMU listens; the other end goes away and comes back | yes | 3 with the guest program | healthy, 3 of 3 | healthy, 3 of 3 |
| QEMU is told to send its running guest to another QEMU (a "migration") | yes | 3 and 3 | fault, 6 of 6: it stays in its first stage, "setup" | fault, 6 of 6 |
| The same | no | 3 and 3 | healthy, 6 of 6: "completed" | healthy, 6 of 6 |

The runs of the monitor's steps in the table had QEMU's trace option added to the command line. One more run
without it, one with the 64-bit emulator, and one more of each script with KVM, where the processor runs the guest
itself, gave the same picture on both builds. `tools/check_qemu_reconnect.py` showed the fault on both as well.

Three things came out that the first build had not shown:

- **It is not only the socket.** A migration started while the card plays hangs in the same way. What the two have
  in common is that QEMU makes the connection in the background.
- **It ends when the sound ends.** A stuck QEMU was kept for 40 seconds more, once on each build, and stayed
  stuck. When the sound card was then reset from the monitor, QEMU was connected and its main thread at rest three
  seconds later. The reset did that each time it was tried, 7 of 7 on each build.
- **Where it sticks can be seen.** QEMU can print a line at chosen points of its work ("trace points"). Where the
  socket was tried from the monitor with the sound playing, 6 runs on each build: two background connections
  started, two results handed to the main loop, one taken by it. The second result is the one that is not
  collected. Without sound, 5 runs on each: four, four and four. For the migration: one started, one handed over
  and none taken with the sound, and one, one and one without.

The three tests of the explanation above:

| Test | What it showed |
|---|---|
| The trace points | The result is handed over and not taken, as the third point says |
| What the main thread does while it is stuck (`strace` for two seconds, `gdb` five times) | It asks the system "anything for me?" without waiting, between about 18,000 and 115,000 times a second depending on the machine the run was given; all five samples of every reading were inside that call. As the fourth point says |
| An experiment on 11.2.0-rc4: one line of QEMU changed, so that such a result counts as ordinary work and not as work for idle times | With the sound playing, QEMU connected again and the migration completed: healthy in all 4 cases from the monitor and all 5 with the guest program |

The experiment is a test of the explanation. Whether that line is a safe repair for everything else in QEMU that
works the same way was not looked at; that is for the QEMU project.

### The relay as the side that connects

With QEMU listening (`server=on,wait=off`) and the relay given `SMOOTH_TABLET_CONNECT`, against the same QEMU with
the same 512-byte program playing sound. Two runs, the second with the relay as it is now; in both, every line came
out as below and the main thread used 1 to 2 % of a processor core at every look:

| What was done | Three seconds later |
|---|---|
| Relay started 2.5 s before QEMU | connected |
| Relay stopped, three times | not connected |
| Relay started again, three times | connected |
| Relay killed and started again at once | connected |
| QEMU killed and started again, the relay left running | connected |

A QEMU that is killed leaves its socket file behind. The relay then reports `Connection refused` once and keeps
trying, and the next QEMU replaces the file.

Then the real guest was wired this way (15 December 2026: Windows 95 with Wacom's driver, QEMU 11.1, the relay
running as a service), and the tries under "When it happens" were made again with the game playing music. Before
anything was done, QEMU's main thread used 3 % of a processor core and the sound card raised 106 interrupts
between two reads of QEMU's counter (`info irq`, line 5). An interrupt is the card telling the processor that it
has played a block and wants the next. The two reads were about six and a half seconds apart, a wait of five
seconds plus the time one read takes, and every row below was read the same way:

| What was done to the relay | Main thread | Serial line (`info chardev`) | Sound card interrupts between the two reads | Windows |
|---|---|---|---|---|
| Restarted | 4 % | connected | 106 | opened its Start menu at Ctrl+Esc |
| Restarted again | 2 % | connected | 105 | the same |
| Stopped (read while it was away) | 3 % | `disconnected:`, rightly | 107 | picture still changing |
| Started again after 30 seconds away | 3 % | connected | 106 | picture changing, so the check below could not tell |
| Killed; its service manager started it again 5 s later | 2 % | connected | 106 | opened its Start menu (seen in the saved picture) |

Each row was read within three quarters of a minute of the step. The relay reported QEMU's connection in the same
second in which it was started, all four times. With the earlier wiring a restart of the relay had stopped QEMU in
both tries (above, "When it happens"). Whether Windows opened its Start menu was told by comparing the picture
before and after the key, which says nothing while the game is changing the picture by itself. After the last row
Windows also opened its Shut Down window from the keyboard and restarted when told to. Nobody listened to the
sound: that it went on is what the interrupt counts say.

After a restart of the relay the guest's driver has to ask for pen reports again, which it does when Windows
starts. Three starts of Windows with this wiring (QEMU started, Windows restarted inside the same QEMU, QEMU shut
down and started again with the relay left running): the driver asked each time, and single jumps of the pointer
landed on the exact pixel in 30 of 30, 12 of 12 and 8 of 8 moves (41 of the 50 longer than 127 pixels). Only the
summary lines of these three runs were kept, not the readings move by move. Taps and drags were not repeated.

A QEMU that is shut down in the ordinary way removes its socket file (seen once). With no file there the relay
reported `No such file or directory` once and kept trying; it was connected within a second of QEMU's start, at
both starts. The socket was handed to the relay's group by a script after each start, as the README describes
under "Running as services".

### Repeat it on your own QEMU

    python3 tools/check_qemu_reconnect.py --qemu /usr/bin/qemu-system-i386

It needs Linux and a QEMU for PCs, version 9.2 or newer (where the option `reconnect-ms` came in), with the `sb16`
sound card. It takes under a minute and ends with status 1 when it saw the fault, 2 when it could not check. Run it
as an ordinary user; it listens only on Unix sockets in a temporary folder that it removes.

The two scripts of the part above need `socat` and no Python, and work the same way: Unix sockets in a temporary
folder, removed at the end, about a minute each.

    sh tools/qemu_fault_repro.sh -q /usr/bin/qemu-system-i386
    bash tools/qemu_report_steps.sh -q /usr/bin/qemu-system-i386 -t

Both end with status 0 when the fault showed where the sound plays and nowhere else, which is what they expect of a
QEMU that has it. On a QEMU without the fault they end with status 1, and their lines say `healthy` for every case.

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
- **Tablet mode has the same limits and a few of its own.** One driver, one screen size, a script as the only
  viewer. The right button and a double click were each tried once and looked at, not measured. Whether the pointer
  speed set in the guest matters in tablet mode was not tried.

## Repeat it on your own guest

```sh
python3 tools/measure_pointer.py --port 5911                          # straight to QEMU
python3 tools/measure_pointer.py --port 5910                          # through the relay
python3 tools/measure_pointer.py --port 5911 --step 110 --gap 0.015   # try another step and gap
python3 tools/measure_pointer.py --port 5910 --mode tap  --area 90,70,590,330    # presses the button
python3 tools/measure_pointer.py --port 5910 --mode drag --area 90,70,590,330    # presses the button
python3 tools/measure_pointer.py --port 5910 --mode quick --area 90,70,590,330 --count 100 --hold 0.02 --every 0.1
python3 tools/measure_pointer.py --port 5910 --tablet-area 167.9,166.1,4872.9,3613.0   # tablet mode: check the area
```

The plain mode needs a guest that draws the standard arrow pointer into the picture, the guest's pointer acceleration
off, and nobody else using the guest meanwhile. A run of 30 moves takes a few minutes.

The tap and drag modes press the left button, so read the notes at the top of the script first. They need a paint
program open in front in the guest, a tool that draws thin black marks on white, `--area` set to a rectangle of the
screen well inside the white canvas, and the canvas cleared between runs. `--mode quick` needs the same, with a tool
that draws a single pixel for a tap.

In tablet mode, run the plain moves with `--tablet-area` set to the relay's `SMOOTH_TABLET_AREA`. If the moves land
off target by an amount that grows evenly across the screen, your guest's driver uses another part of the tablet, and
the last summary line gives the value to set. Trust it only when the line before it reports a worst reading of 2
pixels or less.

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
| `2026-12-13-windows95-qemu11-tablet.tsv` | Tablet mode: 60 plain moves, the 30 moves with the first area (`tablet-first-area`), 30 taps, 30 drags and five runs of quick taps, all `tablet`; then three runs of quick taps by mouse steps (`relay`) |

Columns for plain moves: the label, the number of the move, the start and target asked for, the length of the move,
where the pointer was read before and after (`found_start`, `landed`), and the error per axis.

Columns for taps and drags: the label, the mode, the number, the start and target asked for, the length, the number of
new black pixels (`mark_pixels`), where the mark says the button went down and came up, and the two errors. For a tap
the release columns are empty and the last column holds a remark when the mark is a line (`mark is 127 wide`).

Columns for quick taps: the label, the mode, the number of the tap, where it was sent, and whether that pixel turned
black (`yes` or `no`).
