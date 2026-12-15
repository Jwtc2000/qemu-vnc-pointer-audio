**Tool disclosure:** this problem was found, analysed and written up with the help of an AI tool (an LLM coding
assistant, Anthropic's Claude). I have run the steps below myself and checked the statements in this report. What was
not tested is listed under "Not tested".

## Host environment
 - Operating system:            Ubuntu 24.04.5 LTS (a GitHub-hosted runner: the builds from source were made and run there)
 - OS/kernel version:           `Linux runnervmdxvd2 7.0.0-1020-azure #21~24.04.2-Ubuntu SMP PREEMPT Tue Nov 10 01:36:36 UTC 2026 x86_64 x86_64 x86_64 GNU/Linux`
 - Architecture:                x86_64
 - QEMU flavor:                 qemu-system-i386 (qemu-system-x86_64 does the same)
 - QEMU version:                v11.2.0-rc4 (commit 20c0565dea3c, `QEMU emulator version 11.1.94`), which was the head
   of master on 15 December 2026, and v11.1.4 (commit d82d18399754). Both were built from source with `../configure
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

While an emulated Sound Blaster 16 is playing, QEMU's main loop does not take the result of a `QIOTask` that ran in
a worker thread (`qio_task_run_in_thread()`). From the moment such a result is waiting, QEMU's main thread uses
100 % of a host CPU. Two users of such tasks were tried, and both hang:

- A client socket chardev with `reconnect-ms` whose peer went away is not connected again while the playback lasts,
  although a new listener is waiting. `info chardev` goes on saying `filename=disconnected:unix:line.sock`, and
  QEMU makes no further attempt.
- An outgoing migration (`migrate -d unix:...`) stays in the status `setup`.

This does not pass by itself: 40 s later the chardev was still disconnected and the main thread still at 100 %. It
ends when the playback ends: three seconds after a reset of the card, the waiting result has been taken, the
chardev is connected and the main thread is idle.

Without the playback the same steps work: the chardev is connected again within seconds, the migration completes,
the main thread stays idle. A chardev that listens (`server=on,wait=off`) was not affected while the sound played.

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
top -H -b -n 1 -p $QEMU_PID | sed -n '/PID/,$p'
```

The output below is from 11.2.0-rc4, from runs that also had the option of "What QEMU's trace points show" on
QEMU's command line. Without that option the picture is the same.

**Expected:** the chardev is connected to the new listener and QEMU is idle. This is what happens when step 3 is
left out:

```
line: filename=unix:line.sock
    PID USER      PR  NI    VIRT    RES    SHR S  %CPU  %MEM     TIME+ COMMAND
  12881 runner    20   0 1453740  34880  15980 S   0.0   0.4   0:00.02 qemu-sy+
  12883 runner    20   0 1453740  34880  15980 S   0.0   0.4   0:00.00 call_rcu
  12885 runner    20   0 1453740  34880  15980 S   0.0   0.4   0:00.08 CPU 0/T+
```

**Actual:** the chardev stays disconnected and the main thread spins (11.1.4 does the same):

```
line: filename=disconnected:unix:line.sock
    PID USER      PR  NI    VIRT    RES    SHR S  %CPU  %MEM     TIME+ COMMAND
  12811 runner    20   0 1453776  34616  15652 R  99.9   0.4   0:06.22 qemu-sy+
  12813 runner    20   0 1453776  34616  15652 S   0.0   0.4   0:00.00 call_rcu
  12815 runner    20   0 1453776  34616  15652 S   0.0   0.4   0:00.08 CPU 0/T+
```

## Additional information

### It ends when the playback ends

After step 5, a reset of the card's DSP is enough:

```sh
printf 'o/b 0x226 1\no/b 0x226 0\n' | socat -t 1 - UNIX-CONNECT:monitor.sock > /dev/null
sleep 3
echo 'info chardev' | socat -t 1 - UNIX-CONNECT:monitor.sock | grep '^line:'
```

This prints `line: filename=unix:line.sock`, and the main thread is idle again. The trace points of the section
after next then show three tasks started and three results taken.

To clean up: `kill $QEMU_PID $LISTENER`.

### The same with an outgoing migration

In an empty directory again:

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

With the sound playing this prints `Status: setup` (the two words have tabs between them), the main thread is at
100 %, and the trace points show one task started, its result handed over and not taken. Without the lines of
step 3 it prints `Status: completed`, the main thread is idle, and the one task's result is taken.

To clean up: `kill $QEMU_PID $LISTENER`.

### What QEMU's trace points show

With `-trace 'qio_task_thread_*'` added to the command line of step 2, these are all the lines of those trace points
that QEMU has printed by step 5 (11.2.0-rc4):

```
qio_task_thread_start Task thread start task=0x55a9b1ed18a0 worker=0x55a9726ec020 opaque=0x55a9b1ed2220
qio_task_thread_run Task thread run task=0x55a9b1ed18a0
qio_task_thread_exit Task thread exit task=0x55a9b1ed18a0
qio_task_thread_source_attach Task thread source attach task=0x55a9b1ed18a0 source=0x7f6cec000b70
qio_task_thread_result Task thread result task=0x55a9b1ed18a0
qio_task_thread_start Task thread start task=0x55a9b2893890 worker=0x55a9726ec020 opaque=0x55a9b1ed2220
qio_task_thread_run Task thread run task=0x55a9b2893890
qio_task_thread_exit Task thread exit task=0x55a9b2893890
qio_task_thread_source_attach Task thread source attach task=0x55a9b2893890 source=0x7f6ca0000c30
```

The first task is the connection made at the start. The second is the first new attempt after the listener went
away. Its worker thread has finished and has attached the source that carries its result, and
`qio_task_thread_result` does not follow. No third task had been started by then. Without the sound, QEMU was at
its fourth task at the same point, and each of the four ended with `qio_task_thread_result`.

### Where the main thread is

`strace -c -p $QEMU_PID` for two seconds, on the main thread, while it spins (11.2.0-rc4):

```
% time     seconds  usecs/call     calls    errors syscall
------ ----------- ----------- --------- --------- ----------------
 97.07    0.178924           4     36008           ppoll
  1.94    0.003571          35       101         1 futex
  0.50    0.000920           4       193           read
  0.50    0.000914           4       193           write
```

How many calls fit into the two seconds depends on the machine: a later run of the same build, on another host of
the same kind, counted 223223. The calls look like this, with a timeout of zero:

```
ppoll([{fd=3, events=POLLIN}, {fd=5, events=POLLIN}, {fd=6, events=POLLIN}, {fd=8, events=POLLIN}, {fd=9, events=POLLIN}], 5, {tv_sec=0, tv_nsec=0}, NULL, 8) = 0 (Timeout)
```

`gdb -p $QEMU_PID -batch -ex "thread 1" -ex "bt 16"`, five times 0.3 s apart, gave the same eight frames each time.
(A debugger tends to find a thread inside a system call, so this says less than the count above.)

```
#0  0x00007fb989f1bc90 in ppoll () at /lib/x86_64-linux-gnu/libc.so.6
#1  0x000055630bce71b2 in ppoll (__ss=0x0, __timeout=0x7ffc2c39d580, __nfds=<optimized out>, __fds=<optimized out>) at /usr/include/x86_64-linux-gnu/bits/poll2.h:88
#2  qemu_poll_ns (fds=<optimized out>, nfds=<optimized out>, timeout=<optimized out>) at ../util/qemu-timer.c:343
#3  0x000055630bce45fe in os_host_main_loop_wait (timeout=0) at ../util/main-loop.c:343
#4  main_loop_wait (nonblocking=nonblocking@entry=0) at ../util/main-loop.c:627
#5  0x000055630ba1a679 in qemu_main_loop () at ../system/runstate.c:1082
#6  0x000055630bc22e60 in qemu_default_main (opaque=opaque@entry=0x0) at ../system/main.c:50
#7  0x000055630b695919 in main (argc=<optimized out>, argv=<optimized out>) at ../system/main.c:93
```

### Why, as far as I can tell

From reading the source at 20c0565dea3c. The three numbered lines below are the same in v11.1.4 apart from their
numbers, and so is `control()`. `i8257_dma_run()` has one more early return on master, for a controller that the
guest has disabled; the steps above do not disable it.

1. `i8257_dma_run()` (`hw/dma/i8257.c:385`) schedules itself again with `qemu_bh_schedule_idle()` for as long as a
   channel is unmasked and has a request pending, and the Sound Blaster holds its request for the whole of a playback
   (`control()` in `hw/audio/sb16.c`). So an idle bottom half is scheduled all the time. `git grep` finds no other
   caller of `qemu_bh_schedule_idle()` in the tree.
2. `aio_ctx_check()` (`util/async.c:329`) returns true when any bottom half is scheduled, idle ones included.
   (`aio_compute_bh_timeout()` does tell them apart, and gives idle ones 10 ms.) So the GSource of the main
   AioContext, which has the default priority, is ready after every poll.
3. `qio_task_thread_worker()` (`io/task.c:138`) hands the result of a threaded task to the main loop with
   `g_idle_source_new()`, that is at `G_PRIORITY_DEFAULT_IDLE`. GLib dispatches only the ready sources of the highest
   priority that has one, so `qio_task_thread_result()` is not called while (2) holds.
4. Once it has been prepared, that idle source stays flagged as ready, so every pass that prepares the poll ends
   with a timeout of 0. So the main loop polls without waiting, which is the 100 %.

### An experiment that fits this explanation

This is a test of the explanation and not a patch. With one line added to `io/task.c` at 20c0565dea3c,

```diff
     task->thread->completion = g_idle_source_new();
+    g_source_set_priority(task->thread->completion, G_PRIORITY_DEFAULT);
     g_source_set_callback(task->thread->completion,
```

the steps above give the expected result with the sound playing: the chardev is connected again (four tasks
started, four results taken), the migration completes (one task, its result taken), and the main thread is idle.
That was one run, with TCG.

### Possibly related

- #469 ("SB16 audio playback freezes emulation in Windows 95 guest"). A comment on its Launchpad original (bug
  1873769, 2 July 2020) says that the GTK display is only updated when the main loop becomes idle, and that it never
  does while the SB16 plays, because of `hw/dma/i8257`. That would be the same bottom half starving another
  low-priority source. I have not tried a GTK display.
- "[PATCH 0/3] hw/audio/sb16: reduce the CPU load" (Volker Rümelin, July 2025,
  https://lore.kernel.org/qemu-devel/48576e83-54ba-4ebd-8a3e-6b8306655483@t-online.de/), whose cover letter says that
  patch 2/3 fixes #469. The series changes `hw/audio/sb16.c` only, and that file's history on master has no commit
  of it, so it does not seem to have been merged. I have not tried it.

### A way round it

For the chardev: let QEMU be the side that listens (`server=on,wait=off`) and have the other program connect.

### Not tested

- Other devices that use the i8257 (the floppy controller, for one), and other users of threaded QIOTasks.
- A chardev that listens, without the sound.
- Displays (everything here ran with `-display none`), hosts other than Linux, and QEMU older than 11.1.3.
- With Windows 95 as the guest (TCG, the distribution's build of 11.1.3), the guest itself also stood still while
  this lasted. Why was not looked into, and it was not tried again on a build from source.

### Why this is not marked confidential

`sb16` is not among the devices that master marks as `secure` in `-device help`, and what was seen stays with the
one QEMU process: a busy main thread, these two operations not finishing and, in the one case under "Not tested",
its guest standing still.

/label ~"kind::Bug"
