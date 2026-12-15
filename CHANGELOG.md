# Changelog

The scripts were written and tested against one running guest (Windows 95 in QEMU, used from a touch viewer). Each entry
is a step that was tried on that guest; the commits up to the first README replay those steps from the working copy.

## Pointer

- **Pattern found by measurement.** A pointer move sent as one VNC event moved the guest pointer at most 127 pixels per
  axis; events sent with no pause lost everything after the first. Steps of 60 pixels 5 ms apart lost one step now and
  then. Where the movement is lost was not determined: QEMU's source shows it sending the rest of a large move in further
  packets, so the loss is after that (see README).
- **Relay added.** Moves are re-sent as steps of at most 110 pixels, 35 ms apart, rapid moves merged, the guest pointer
  pushed into the top left corner once per connection. Scripted jumps across a 640x480 screen and fast bursts of small
  moves all landed on the target; by hand from a touch viewer the pointer was "much better".
- **Fixed:** connections to the display stayed open after a viewer left (socket closed without shutdown while another
  thread was reading it).

## Tablet mode

Asked later: could the trouble with the relative mouse be avoided instead of worked around? What is borrowed here and
what is not is in `CREDITS.md`.

1. **QEMU's own serial tablet** (`-chardev wctablet`) with Wacom's PenPartner driver for Windows 95: the pointer went
   to the right place, the button was the wrong way round. Not usable for taps with this driver.
2. **A stand-in tablet outside QEMU,** a script on a socket that QEMU uses as the guest's serial port: worked fully.
   Found on the way: the driver takes a press that comes with a jump at the place the pen had before.
3. **Built into the relay** as an option (`SMOOTH_TABLET`). The mouse steps stay as they were and are used whenever
   the guest is not using the tablet. A report waits until the guest has read the one before it.
4. **The part of the tablet the driver spreads over the screen** was a little off at the top: 4 of 30 moves landed
   one pixel high. Fitted again to all readings: 60 of 60 on target.
5. **5 quick taps of 550 left no dot.** The driver now and then acts as if a report had not come, the more often the
   closer it follows the one before. Each button state is now sent twice, 20 ms apart: 600 of 600 in the recorded
   runs, and 890 of 890 in an earlier form of the same check that was not kept. Tried and dropped: the press three
   times in one go (stray lines), and filler bytes after each report (lost nearly every tap).
6. **The measurement script** got a mode for many quick taps (`--mode quick`) and a way to work out the tablet's
   area for another driver (`--tablet-area`).
7. **Licences checked before publication.** The few lines taken from QEMU's `wctablet.c` are under the MIT licence
   and are credited with its notice. The tests' report reader had followed the Linux kernel's driver too closely for
   a repository under the MIT licence; it was written again from the layout alone.
8. **Checked once more against the originals.** The notice in `CREDITS.md` is QEMU's word for word. It is now also in
   `vnc_pointer_relay.py`, next to what was taken, because that file is often copied on its own. The list of what
   was taken was three entries short (how the driver's bytes are cut into commands, how a position is put into a
   report, and one number) and now has seven. A test keeps the notice in both places.
9. **Eight cases off the usual path, found by three reviews of the pull request.** None is met with one viewer and a
   guest that keeps reading, and none changes a recorded measurement.
   - When QEMU's connection ended at the moment a report was going out, the viewer that sent it was cut off. The
     socket is now closed with the tablet's lock held, and a closed socket counts as having nothing unread.
   - A report that could not be sent was remembered as said. Now only what went out is.
   - A viewer that left let go of the pen's button even when another viewer had pressed it since. Now only its own.
   - A button held on the pen when the guest stopped reading stayed held there, and the next report after the guest
     read again dragged from the old place to the new one. Now it is let go where the pen was, first. The same
     now holds for a viewer that leaves while the guest is not reading, and for a press of which only the first of
     its two reports went out; after such a half-made report the mouse is also pushed into the corner again,
     because the pen may have moved the pointer.
   - A socket file left at the tablet's path was replaced whenever a connection to it failed. Now only when the
     connection is refused, which means nothing listens; any other failure is reported and the file left alone.
   - In the measurement script a quick tap could land under the pointer where it is parked while the picture is
     read, and was then counted as lost. No tap goes there now. The recorded runs had none within 32 pixels of it.

10. **QEMU stood still when the relay was restarted.** A newer relay was put in place under the running guest while
    the game played music, and Windows stopped reacting at once: QEMU's main thread had one processor core fully
    busy and never connected to the relay again. First guess, a snapshot taken a moment before: wrong, the same
    with no snapshot. Second guess, the relay: wrong as well. It happens with no relay and no guest system, to a
    QEMU 11.1 that is told to connect to a socket again and again (`reconnect-ms`) while its Sound Blaster plays.
    Twice of twice on the real guest with music, never in two tries with Windows silent.
    `tools/check_qemu_reconnect.py` is that check, for anyone's QEMU.
11. **The relay can be the side that connects** (`SMOOTH_TABLET_CONNECT`), to a socket that QEMU listens on
    (`server=on,wait=off`). A QEMU wired that way did not have the fault. The relay tries every second while there
    is nothing to connect to, or nothing it may open, and says why once. Tried against QEMU 11.1 with its sound
    card playing and no guest system: relay first, relay restarted three times, relay killed, QEMU killed, and the
    two were connected again each time. The README now shows this wiring; the older one (`SMOOTH_TABLET`) stays,
    with a warning. Not yet tried on the real guest.
12. **Three findings of the review of that change.** The relay connected again at once after a connection ended, so
    another end that takes every connection and drops it would have been tried without a pause: it now waits a
    second, as after a failed try. The check let QEMU run before the other end of its serial line was there, so the
    program's one letter could go out unheard and a healthy QEMU be reported as not checkable: QEMU now starts
    paused. And one test closed its socket file to everyone a moment after something could have connected to it.
13. **Eight points from a second read of the same change,** all in the check and the documents, none in the relay.
    A QEMU that cannot start (no such sound card, say) creates its control socket before it says so: the check
    then gave its own guess for the reason and dropped QEMU's words; it now passes them on. An error on the way
    could end the check with status 1, which is the status that means "fault seen"; everything that stops it is
    now status 2. Ended from outside, it left its QEMU running; it now takes it along. The stand-in QEMU of the
    tests was kinder than a real one in two places and could not have caught the fault of entry 12; now it can.
    It needs QEMU 9.2 or newer, which is now said. One row of the readings said the healthy QEMU waited 12 to
    13 ms on each of 145 calls a second, which cannot be: the saved trace has a wait on every second call.
14. **The new wiring on the real guest** (15 December 2026). With QEMU listening and the relay connecting, Wacom's
    driver asked for pen reports at each of three starts of Windows, and 50 of 50 scripted moves landed on the
    exact pixel. With the game playing music the relay was restarted twice, stopped for 30 seconds and killed
    once: QEMU carried on each time, where the earlier wiring had stopped it at the first restart. Handing the
    socket over by a script after each start of QEMU, until then tried with a stand-in only, worked at both
    starts. Taps, drags and use by hand were not repeated with this wiring.
15. **The fault looked for in QEMU's own source, and a report written** (15 December 2026). Until then it had been
    seen on one distribution's build of 11.1.3. Built from the QEMU project's source, the newest release (11.1.4)
    and the head of its master branch that day (11.2.0-rc4) both have it: with the sound playing in 6 of 6 tries on each,
    without it in none of 6. Three things were new. An outgoing migration hangs in the same way as the socket. The stuck state
    ends when the sound ends. And QEMU's own trace points show where it sticks: a result that a helper thread
    hands to the main loop is not taken. One line of QEMU changed as an experiment made everything finish, which
    is what the explanation in `docs/measurements.md` predicts. The report follows the QEMU project's rules for
    reports (`docs/reporting-to-qemu.md`). Its steps need no disk image, and `tools/qemu_report_steps.sh` runs
    them as the report's page gives them, so the text that would be sent is the text that was tried. Not sent.

Tablet mode was tried by hand from a touch viewer the evening it was first installed, with the relay as the side
that listens: "cursor sync is perfect". That is one session and
an impression, not a count. Open: one driver, one guest, one screen size.

## Sound

1. First page: raw stream and MP3 stream, volume boosted six times because the test music was quiet.
2. "Choppy" on the phone: added a cushion of silence at the start of the MP3 stream; mono.
3. "Distorted, worse over time": loud passages were clipping under the fixed boost, and the guest's sound runs slightly
   behind real time. Boost made automatic; stream fed by the clock, missing time filled with silence.
4. "Clicks and pops": the automatic boost stepped the level at every loud sound. Boost switched off (and, after the
   review below, its code removed).
5. "Cuts when speech starts between screens": filling every short delay with silence cut into speech. Fill only when
   a full second is missing.
6. Recorded a minute of play: the guest pauses its sound 0.2 to 1 s while loading and resumes where it stopped. Lost
   time is now paid back only during quiet passages, with a fade.

7. "Cursor is perfect, sound still needs work." Recorded at the source again, with the game running:
   - The page itself changes nothing: its MP3 stream sat a steady 3.00 s behind the source for over a minute, with
     nothing put in or left out. The sound came at 99.8 % of real time; apart from the two moments where the music
     ends and starts again, no wait between two pieces was longer than 14 ms.
   - The game has a music volume of its own, and it stood at 5 of 8 steps. At the top step the music is about three
     times as loud (10 dB) and speech is as before.
   - The rule from step 6 took this game's music for a "quiet passage": its loudest sample was below the rule's
     limit. So after every pause of the guest a silence was cut into the music within a second. Replayed with 15
     pauses put in by hand, the old rule put a silence of 0.2 to 0.7 s into the music after each of them.
   - Wrong turn: the first recordings showed a pause of 0.2 s at every tap. The taps were not the cause. Each pause
     came from the screenshot taken through QEMU's monitor to see what the tap had done. Such a pause loses no
     time either: QEMU delivers the missing sound in one piece afterwards. The first version of the new rule paid
     for it all the same (one slice for each screenshot); it now waits 0.2 s before paying anything back.

   Lost time is now paid back by making a silence longer where there already is one, and otherwise by playing a
   short, matching slice of the sound twice (see the README, "When the guest's sound pauses"). A silence goes into
   the sound only when more than 2 s are owed. Chunks that end in the middle of a frame are put together first.

8. Two cases found by a review of the pull request, neither of them met with the game tried here (its sound is the
   same on both sides and comes in pieces of 1816 bytes):
   - Left and right were added up before two pieces of sound were compared. Sides that are each other's opposite add
     up to silence, and any slice fits silence. The two sides are now compared apart. For sound that is the same on
     both sides, or on one side only, what comes out is the same byte for byte as before (tried with a tone and with
     noise). The search takes about half as long again.
   - Sound that came in pieces shorter than 8 ms (1408 bytes) was never stretched, because a slice needs that much to
     fade into. Short pieces are now put together first.
   - Left as it is, and written down under the README's Limits: the quick search for a slice looks at every fourth
     frame first and so misses a fitting slice in a sound that changes from each frame to the next (tried: a wave of
     random values, repeated). Looking at every place found it and took about 170 ms a try, against 6 ms.

Open: step 7 has been checked with a tone and against recordings, not yet by ear.

## Review before publication

A review of the whole repository (each finding checked a second time before it was accepted) found faults that the tests
on the one guest had not shown. Fixed:

**Pointer relay**
- A button press or release that arrived while moves were waiting was merged with them: a tap followed by a move became
  a drag, and a press could land in the wrong place. Presses and releases are now never merged and happen at their own
  place.
- Every move was sent twice, doubling the delay; picture requests and key presses waited behind the pointer. Moves are
  sent once, the pointer is paced on its own thread, picture requests pass at once, and keys keep their order around clicks.
- A display with a VNC password, or a viewer message the relay did not know (remote resize, for example), silently
  ended the smoothing. The common extension messages are now understood, and the relay says on standard error when it
  stops interpreting and why.
- No limit on viewers, no time limit on the greeting, clipboard text buffered whole: now 8 viewers, 15 seconds, 1 MiB.

**Sound page**
- A listener who left while the guest was silent kept a place for ever; three of them locked the page. The page now
  checks once a second that the listener is still there.
- A gap of any length was filled with silence in one piece. Fills are now at most one second, and after five seconds
  without sound nothing is filled (the guest was silent, not stalled).
- A long head start (`RETRO_PREFILL`) blocked the MP3 stream before it began; the last piece of a stream was dropped;
  a missing `lame` gave an empty reply. All fixed; `lame` is found on the search path and its absence is reported.
- The volume boost code and its setting are gone.
- The page refuses requests under a name it was not told about and sends headers that stop other pages from framing or
  reading it.

**Sound reader:** a listener that left was reported as the guest closing the connection; skipped data is no longer held
in memory.

**Measured afterwards:** `tools/measure_pointer.py` added, with its readings in `measurements/`. 30 fixed moves: 6 on
target straight to QEMU, 30 through the relay; and the same moves at three step sizes and four gaps (table in
`docs/measurements.md`).
Taps and drags measured too, from the marks they leave in a paint program: without the relay every tap became a short
drag (0 of 30 clean), with it 30 of 30; drags 7 of 30 without, 29 of 30 with.

**Also:** tests added (`tests/`, no QEMU needed), limits added to the example service files, README corrected where it
was wrong or said more than had been tested.

## Made readable

The scripts did the right thing but were hard to read: several statements to a line, one-letter names, few
descriptions. They were rewritten for reading, with no change in what they do:

- One statement per line, lines of at most 100 characters, names that say what a thing is, a description on every
  function, type hints, and names in place of bare protocol numbers. `tests/test_style.py` keeps it that way.
- Checked against the versions before: the measurement script sends the same bytes with the same pauses in every mode
  (compared against a pretend guest) and gave the same readings on the real guest, row for row, for the first 10 moves
  with and without the relay; the sound page's pacing gave the same output for the same input; the web page it serves
  differs only in layout (line breaks, spacing, three optional semicolons) and comments.
- Three things do differ. The sound reader's messages say "the guest" where they said "the VM". The measurement script
  refuses an `--area` that reaches past the edge of the screen (it accepted one up to 79 pixels too far), and closes its
  connection when it is done.

**Tests:** 42, up from 23. New: a pretend guest with the 127-pixel limit (`tests/fake_vnc.py`); the measurement script
against it, alone and through the relay; the sound reader against a known sound. They run on GitHub for every push and
pull request (`.github/workflows/tests.yml`).

**Documentation:** the method, the full tables and the limits of the measurements moved from the README to
`docs/measurements.md`; the README keeps one summary table.

## Password displays and larger screens

Two limits of the relay went:

- **A VNC password.** The relay used to give up on a display with a VNC password and pass the connection through
  without smoothing. It now reads along on both sides while the viewer and the display greet each other, and follows a
  sign-in with a VNC password as well as one without. It does not need the password: the viewer answers the display's
  challenge, and the relay passes both on unchanged. Connections that sign in with TLS or SASL are passed through
  unchanged, as before.
- **Screens larger than 1280x1024.** The push into the corner on a viewer's first pointer message was a fixed 1279 by
  1023 pixels. It is now as long as the screen the display reports in the greeting, and never shorter than before, so
  nothing changes on screens up to 1280x1024.

How it was checked:

- **The real guest** (Windows 95, 640x480, no password): 10 scripted moves straight to QEMU and 10 through the changed
  relay gave the same readings, row for row, as the recorded ones (2 and 10 on target).
- **QEMU 11 with no guest system in it:** through the relay, a scripted viewer signed in with protocol versions 3.3, 3.7
  and 3.8, with and without a VNC password. All six worked, and each time the relay split a pointer jump into steps. A
  wrong password was turned away.
- **Larger screens:** the pretend guest only (1920x1200 with its pointer in the far corner). No real guest with such a
  screen was tried.
- **The tests themselves:** each new test was seen to fail with the relay broken on purpose in the way it guards
  against (five ways).

Still as before: the sound reader and the measurement script need a display without a password.

**Tests:** 54, up from 42. The pretend display (`tests/fake_vnc.py`) can ask for a VNC password and speaks the three
protocol versions; like a real one it says each part of the greeting only after the viewer's part before it, so a relay
that held something back would be caught waiting.

## The documentation is tested too

The audits of the README had found a quoted example that was not in the readings and defaults that had to be compared
with the code by hand. `tests/test_docs.py` now does the part a program can do: every link to a file or heading in the
repository leads somewhere, the settings tables list every setting the scripts read with its real default, every test
file is named, and the number of tests the README gives is the number there are. Links to other web sites are not
followed, and whether a sentence is true still takes a reader.

`tests/test_style.py` also asks for type hints on every function. **Tests:** 59.

**Type hints checked.** On GitHub, mypy in strict mode now checks the type hints of the scripts and the test helpers
(an exact version, verified by checksum; `.github/type-check-requirements.txt`). Its first run had thirteen findings in
three files. None was a fault in what the scripts do: values the hints said could be missing, and library types
without their contents named. They were dealt with, with no change in behaviour, and the check is now required.
