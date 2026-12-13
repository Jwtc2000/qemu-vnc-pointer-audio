# Changelog

The scripts were written and tested against one running guest (Windows 95 in QEMU, used from a phone). Each entry is a
step that was tried on that guest; the commits up to the first README replay those steps from the working copy, with
their original times in UTC.

## Pointer

- **Cause found by measurement.** A pointer move sent as one VNC event moved the guest pointer at most 127 pixels per
  axis; events sent with no pause lost everything after the first. Steps of 60 pixels 5 ms apart lost one step now and
  then.
- **Relay added.** Moves are re-sent as steps of at most 110 pixels, 35 ms apart, rapid moves merged, the guest pointer
  pushed into the top left corner once per connection. Exact in every test, and confirmed from a touch viewer.
- **Fixed:** connections to the display stayed open after a viewer left (socket closed without shutdown while another
  thread was reading it).

## Sound

1. First page: raw stream and MP3 stream, volume boosted six times because the test music was quiet.
2. "Choppy" on the phone: added a cushion of silence at the start of the MP3 stream; mono.
3. "Distorted, worse over time": loud passages were clipping under the fixed boost, and the guest's sound runs slightly
   behind real time. Boost made automatic; stream fed by the clock, missing time filled with silence.
4. "Clicks and pops": the automatic boost stepped the level at every loud sound. Boost removed altogether.
5. "Cuts when speech starts between screens": filling every short delay with silence cut into speech. Fill only when
   a full second is missing.
6. Recorded a minute of play: the guest pauses its sound 0.2 to 1 s while loading and resumes where it stopped. Lost
   time is now paid back only during quiet passages, with a fade.

Open: step 6 has been checked against recordings on the host, not yet by ear on the phone.
