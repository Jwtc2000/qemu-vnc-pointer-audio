#!/bin/bash
# The shortest way to see the QEMU fault that tools/qemu_fault_repro.sh checks in five cases:
# the plain steps, one after the other, for reading as much as for running.
#
#   bash tools/qemu_fault_steps.sh [QEMU [sound|silent]]
#
# QEMU's serial port is a socket that QEMU connects to and is told to connect to again
# (reconnect-ms). The guest is a 512-byte program that makes a Sound Blaster 16 play for ever
# ("sound", the default) or does nothing ("silent"). The other end of the socket then goes
# away. A healthy QEMU tries to connect again once a second. With sound playing it never
# learns how its first new try ended, and its main thread spins.
#
# QEMU's own trace points show it: "qio_task_thread_source_attach" is the background thread
# handing its result to the main loop, "qio_task_thread_result" is the main loop taking it.
#
# Needs Linux, bash, socat. Status: 0 = healthy, 1 = the fault was seen, 2 = could not run.
# With HOLD=seconds in the environment the stuck QEMU is kept that long for a debugger.
QEMU=${1:-qemu-system-i386}
KIND=${2:-sound}
WORK=$(mktemp -d) || exit 2
cd "$WORK" || exit 2
QEMU_PID=
PEER_PID=
trap 'kill -9 $QEMU_PID $PEER_PID 2>/dev/null; cd /; rm -rf "$WORK"' EXIT

# 1. The disk: 512 bytes that the BIOS starts. The listing is in tools/qemu_fault_repro.sh.
if [ "$KIND" = sound ]; then
    printf '\xfa\xba\x26\x02\xb0\x01\xee\xb0\x00\xee\xb0\x05\xe6\x0a\xb0\x00\xe6\x0c' > boot.img
    printf '\xb0\x59\xe6\x0b\xb0\x00\xe6\x02\xb0\x00\xe6\x02\xb0\x01\xe6\x83\xb0\xff' >> boot.img
    printf '\xe6\x03\xb0\x0f\xe6\x03\xb0\x01\xe6\x0a\xba\x2c\x02\xb0\xd1\xee\xb0\x41' >> boot.img
    printf '\xee\xb0\x56\xee\xb0\x22\xee\xb0\xc6\xee\xb0\x00\xee\xb0\xff\xee\xb0\x0f' >> boot.img
    printf '\xee\xf4\xeb\xfd' >> boot.img
else
    printf '\xfa\xf4\xeb\xfd' > boot.img                     # cli; hlt; jmp back
fi
truncate -s 510 boot.img
printf '\x55\xaa' >> boot.img

# 2. The other end of the serial port: takes one connection and throws away what comes.
socat -u UNIX-LISTEN:line.sock /dev/null &
PEER_PID=$!
sleep 0.5

# 3. QEMU. No guest system, no display, sound goes nowhere (-audiodev none).
"$QEMU" -accel tcg -machine pc -m 16 -nodefaults -display none \
    -audiodev none,id=snd -device sb16,audiodev=snd \
    -drive file=boot.img,format=raw,if=ide -boot c \
    -chardev socket,id=line,path=line.sock,reconnect-ms=1000 -serial chardev:line \
    -monitor unix:monitor.sock,server=on,wait=off \
    -trace 'qio_task_thread_*' 2> trace.txt &
QEMU_PID=$!
sleep 5
kill -0 "$QEMU_PID" 2>/dev/null || { echo "QEMU did not start: $(cat trace.txt)" >&2; exit 2; }

monitor() {  # one command to QEMU's monitor
    printf '%s\n' "$1" | socat -t 1 - UNIX-CONNECT:monitor.sock | tr -d '\r'
}
main_thread_share() {  # per cent of one processor core used by QEMU's main thread, over 2 s
    local stat=/proc/$QEMU_PID/task/$QEMU_PID/stat before after
    before=$(awk '{print $14 + $15}' "$stat")
    sleep 2
    after=$(awk '{print $14 + $15}' "$stat")
    echo $(((after - before) * 100 / (2 * $(getconf CLK_TCK))))
}
count() {  # how often a trace point has been reached
    grep -c "^$1 " trace.txt
}

echo "$("$QEMU" --version | head -1), $KIND"
echo "before:     $(monitor 'info chardev' | grep '^line:'); main thread $(main_thread_share) %"

# 4. The other end goes away (socat removes its socket file as it ends).
kill "$PEER_PID"
wait "$PEER_PID" 2>/dev/null
sleep 6

# 5. What QEMU does now.
share=$(main_thread_share)
attached=$(count qio_task_thread_source_attach)
taken=$(count qio_task_thread_result)
echo "afterwards: $(monitor 'info chardev' | grep '^line:'); main thread $share %"
echo "background connections: $(count qio_task_thread_start) started," \
     "$attached handed to the main loop, $taken taken by it"
if [ -n "${HOLD:-}" ]; then
    echo "QEMU's process id: $QEMU_PID (kept for $HOLD s)"
    sleep "$HOLD"
fi
if [ "$taken" -lt "$attached" ] && [ "$share" -ge 50 ]; then
    echo "RESULT: the fault. A result was handed over and never taken, and the main thread spins."
    exit 1
fi
echo "RESULT: healthy. QEMU goes on trying to connect, once a second."
exit 0
