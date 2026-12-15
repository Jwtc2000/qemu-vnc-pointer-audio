**Tool disclosure:** this problem was found, analysed and written up with the help of an AI tool (an LLM coding
assistant, Anthropic's Claude). I have run the steps below myself and checked the statements in this report. What was
not tested is listed at the end.

## Host environment
 - Operating system:            Ubuntu 24.04.5 LTS (a GitHub-hosted runner: the builds from source were made and run there)
 - OS/kernel version:           `Linux 7.0.0-1020-azure x86_64`
 - Architecture:                x86_64
 - QEMU flavor:                 qemu-system-i386 (qemu-system-x86_64 does the same)
 - QEMU version:                master at v11.2.0-rc4 (commit 20c0565dea3c, `QEMU emulator version 11.1.94`), and
   v11.1.4 (commit d82d18399754). Both were built from source with `../configure
   --target-list=i386-softmmu,x86_64-softmmu --disable-docs --disable-tools --disable-guest-agent --disable-rust
   --disable-werror`. First noticed with a distribution's build of 11.1.3.
 - QEMU command line:
   ```
   qemu-system-i386 -nodefaults -display none \
       -audiodev none,id=snd -device sb16,audiodev=snd \
       -chardev socket,id=line,path=line.sock,reconnect-ms=1000 -serial chardev:line \
       -monitor unix:monitor.sock,server=on,wait=off
   ```

## Emulated/Virtualized environment
 - Operating system:            none is needed: the steps below start the sound card from the HMP monitor. First seen
   with Windows 95 playing sound through a Sound Blaster 16.
 - OS/kernel version:           not applicable
 - Architecture:                x86 (the default `pc` machine)


## Description of problem
(Found with the assistance of an LLM: see the note at the top.)

While an emulated Sound Blaster 16 is playing, QEMU's main loop never takes the result of a `QIOTask` that ran in a
worker thread (`qio_task_run_in_thread()`). From the moment such a result is waiting, QEMU's main thread uses 100 %
of a host CPU. Two users of such tasks were tried, and both hang:

- A client socket chardev with `reconnect-ms` whose peer went away is never connected again, although a new listener
  is waiting. `info chardev` goes on saying `filename=disconnected:unix:line.sock`, and QEMU makes no further attempt.
- An outgoing migration (`migrate -d unix:...`) stays in the status `setup`.

This does not pass by itself (watched for 40 s). It ends at once when the playback ends: the waiting result is then
taken, the chardev is connected and the main thread is idle again.

Without the playback the same steps work: the chardev is connected again within seconds, the migration completes,
the main thread stays idle. A chardev that listens (`server=on,wait=off`) is not affected, with or without sound.

It happens with TCG and with KVM.

## Steps to reproduce
The steps need `socat`. Run them in one shell, in an empty directory.

1. Start something for QEMU's chardev to connect to.

```sh
socat -u UNIX-LISTEN:line.sock /dev/null &
LISTENER=$!
sleep 1
```

2. Start QEMU with a Sound Blaster 16 and a client socket chardev that reconnects.

```sh
qemu-system-i386 -nodefaults -display none \
    -audiodev none,id=snd -device sb16,audiodev=snd \
    -chardev socket,id=line,path=line.sock,reconnect-ms=1000 -serial chardev:line \
    -monitor unix:monitor.sock,server=on,wait=off &
QEMU_PID=$!
sleep 2
```

3. Make the card play, through the monitor. The writes are: a reset of the DSP (port 0x226); DMA channel 1 masked,
   flip-flop cleared, mode 0x59 (single, auto-initialise, memory to device), address 0x10000, count 0x0fff, unmasked;
   then the DSP commands "speaker on" (0xd1), "output rate 22050 Hz" (0x41 0x56 0x22) and "8-bit auto-initialise
   output" (0xc6, mode 0x00, block length 0x0fff + 1). What is played is whatever the guest's memory holds there.

```sh
socat -t 1 - UNIX-CONNECT:monitor.sock <<'EOF'
o/b 0x226 1
o/b 0x226 0
o/b 0x0a 0x05
o/b 0x0c 0x00
o/b 0x0b 0x59
o/b 0x02 0x00
o/b 0x02 0x00
o/b 0x83 0x01
o/b 0x03 0xff
o/b 0x03 0x0f
o/b 0x0a 0x01
o/b 0x22c 0xd1
o/b 0x22c 0x41
o/b 0x22c 0x56
o/b 0x22c 0x22
o/b 0x22c 0xc6
o/b 0x22c 0x00
o/b 0x22c 0xff
o/b 0x22c 0x0f
EOF
```

4. Take the listener away and put a new one in its place.

```sh
kill $LISTENER
sleep 2
socat -u UNIX-LISTEN:line.sock /dev/null &
LISTENER=$!
sleep 5
```

5. Look at the chardev and at QEMU's threads.

```sh
echo 'info chardev' | socat -t 1 - UNIX-CONNECT:monitor.sock | grep '^line:'
top -H -b -n 1 -p $QEMU_PID | tail -n +7
```

**Expected:** the chardev is connected to the new listener and QEMU is idle. This is what happens when step 3 is
left out:

```
(to be filled in from the run)
```

**Actual:** the chardev stays disconnected and the main thread spins:

```
(to be filled in from the run)
```

Afterwards: `kill $QEMU_PID $LISTENER`.

## Additional information

### The same with an outgoing migration

```sh
socat -u UNIX-LISTEN:migrate.sock /dev/null &
LISTENER=$!
sleep 1
qemu-system-i386 -nodefaults -display none \
    -audiodev none,id=snd -device sb16,audiodev=snd \
    -monitor unix:monitor.sock,server=on,wait=off &
QEMU_PID=$!
sleep 2
```

Then the monitor lines of step 3, and:

```sh
echo 'migrate -d unix:migrate.sock' | socat -t 1 - UNIX-CONNECT:monitor.sock > /dev/null
sleep 5
echo 'info migrate' | socat -t 1 - UNIX-CONNECT:monitor.sock | grep '^Status'
```

With the sound playing this prints `Status: setup` and the main thread is at 100 %. Without the lines of step 3 it
prints `Status: completed` and the main thread is idle.

### It ends when the playback ends

After step 5, a reset of the card's DSP is enough:

```sh
printf 'o/b 0x226 1\no/b 0x226 0\n' | socat -t 1 - UNIX-CONNECT:monitor.sock > /dev/null
sleep 3
echo 'info chardev' | socat -t 1 - UNIX-CONNECT:monitor.sock | grep '^line:'
```

This prints `line: filename=unix:line.sock`, and the main thread is idle again.

### What QEMU's trace points show

(to be filled in from the run)

### Where the main thread is

(to be filled in from the run)

### Why, as far as I can tell

From reading the source at 20c0565dea3c. The lines named here are the same in v11.1.4, apart from their numbers.

1. `i8257_dma_run()` (`hw/dma/i8257.c:385`) schedules itself again with `qemu_bh_schedule_idle()` for as long as a
   channel is unmasked and has a request pending, and the Sound Blaster holds its request for the whole of a playback
   (`control()` in `hw/audio/sb16.c`). So an idle bottom half is scheduled all the time. This is the only caller of
   `qemu_bh_schedule_idle()` in the tree.
2. `aio_ctx_check()` (`util/async.c:329`) returns true when any bottom half is scheduled, idle ones included.
   (`aio_compute_bh_timeout()` does tell them apart, and gives idle ones 10 ms.) So the GSource of the main
   AioContext, which has the default priority, is ready after every poll.
3. `qio_task_thread_worker()` (`io/task.c:138`) hands the result of a threaded task to the main loop with
   `g_idle_source_new()`, that is at `G_PRIORITY_DEFAULT_IDLE`. GLib dispatches only the ready sources of the highest
   priority that has one, so `qio_task_thread_result()` is not called while (2) holds.
4. That idle source says it is ready, with a timeout of 0, each time the loop prepares to poll. So the main loop
   polls without waiting, which is the 100 %.

### An experiment that fits this explanation

This is a test of the explanation and not a patch. With one line added to `io/task.c` at 20c0565dea3c,

```diff
     task->thread->completion = g_idle_source_new();
+    g_source_set_priority(task->thread->completion, G_PRIORITY_DEFAULT);
     g_source_set_callback(task->thread->completion,
```

the steps above give the expected result with the sound playing: the chardev is connected again, the migration
completes, and the main thread is idle.

### Possibly related

- #469 ("SB16 audio playback freezes emulation in Windows 95 guest"). A comment on its Launchpad original (bug
  1873769, 2 July 2020) says that the GTK display is only updated when the main loop becomes idle, and that it never
  does while the SB16 plays, because of `hw/dma/i8257`. That would be the same bottom half starving another
  low-priority source. I have not tried a GTK display.
- "[PATCH 0/3] hw/audio/sb16: reduce the CPU load" (Volker Rümelin, July 2025,
  https://lore.kernel.org/qemu-devel/48576e83-54ba-4ebd-8a3e-6b8306655483@t-online.de/), whose cover letter says that
  patch 2/3 fixes #469. I have not tried it.

### A way round it

For the chardev: let QEMU be the side that listens (`server=on,wait=off`) and have the other program connect.

### Not tested

- Other devices that use the i8257 (`gus`, `cs4231a`, the floppy controller), and other users of threaded QIOTasks.
- Displays (everything here ran with `-display none`), hosts other than Linux, and QEMU older than 11.1.3.
- With Windows 95 as the guest (TCG, the distribution's build of 11.1.3), the guest itself also stood still while
  this lasted. Why was not looked into, and it was not tried again on a build from source.

/label ~"kind::Bug"
