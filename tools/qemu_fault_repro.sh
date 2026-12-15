#!/bin/sh
# Reproducer for a fault in QEMU's main loop. No guest system is needed.
#
# While an ISA DMA device is active (here: a Sound Blaster 16 that is playing), QEMU never takes
# note of a connection that it made in a background thread. Its main thread then spins, using a
# whole processor core. Shown here with a socket chardev that is told to connect again
# (reconnect-ms) and, as a second way in, with an outgoing migration.
#
#   sh tools/qemu_fault_repro.sh [-q QEMU] [-a ACCEL] [CASE ...]
#
#   -q QEMU    the emulator to try (default: qemu-system-i386)
#   -a ACCEL   tcg (default) or kvm
#   CASE       reconnect-sound    QEMU connects and reconnects, sound plays: the fault
#              reconnect-silent   the same without sound: healthy
#              listen-sound       QEMU listens instead, sound plays: healthy
#              migrate-sound      "migrate" to a socket while sound plays: the fault
#              migrate-silent     the same without sound: healthy
#              Default: all five, in this order.
#
# Needs Linux (/proc), socat, and a QEMU for PCs with the sb16 sound card, 9.2 or newer.
# Ends with status 0 when every case behaved as said above, 1 when one did not, 2 when it
# could not run. Run it as an ordinary user: it uses Unix sockets in a temporary folder only.
set -u

QEMU=qemu-system-i386
ACCEL=tcg
while getopts q:a: option; do
    case "$option" in
        q) QEMU=$OPTARG ;;
        a) ACCEL=$OPTARG ;;
        *) echo "usage: $0 [-q QEMU] [-a ACCEL] [CASE ...]" >&2; exit 2 ;;
    esac
done
shift $((OPTIND - 1))
[ $# -gt 0 ] || set -- reconnect-sound reconnect-silent listen-sound migrate-sound migrate-silent

command -v socat >/dev/null || { echo "socat is needed" >&2; exit 2; }
command -v "$QEMU" >/dev/null || { echo "no such program: $QEMU" >&2; exit 2; }

DIR=$(mktemp -d) || exit 2
QEMU_PID=
PEER_PID=
tidy() {
    [ -z "$QEMU_PID" ] || kill -9 "$QEMU_PID" 2>/dev/null
    [ -z "$PEER_PID" ] || kill "$PEER_PID" 2>/dev/null
    QEMU_PID=
    PEER_PID=
}
trap 'tidy; rm -rf "$DIR"' EXIT
trap 'exit 2' INT TERM

# The 512 bytes QEMU starts from the disk. Given as hexadecimal, two digits a byte.
#
# With sound (16-bit real mode, as the BIOS leaves it):
#   fa                    cli
#   ba 26 02              mov dx, 226h      ; Sound Blaster: reset port
#   b0 01 ee  b0 00 ee    out dx, 1 ; out dx, 0
#   b0 05 e6 0a           out 0Ah, 5        ; DMA channel 1: mask it
#   b0 00 e6 0c           out 0Ch, 0        ; reset the byte order flip-flop
#   b0 59 e6 0b           out 0Bh, 59h      ; mode: single, auto-initialise, memory to device
#   b0 00 e6 02 (twice)   out 02h, 0        ; address 0000h
#   b0 01 e6 83           out 83h, 1        ; page 1
#   b0 ff e6 03  b0 0f e6 03   out 03h, 0FFh ; out 03h, 0Fh   ; count: 4096 bytes
#   b0 01 e6 0a           out 0Ah, 1        ; unmask channel 1
#   ba 2c 02              mov dx, 22Ch      ; Sound Blaster: command port
#   b0 d1 ee              D1h: speaker on
#   b0 41 ee b0 56 ee b0 22 ee             41h 56h 22h: output rate 22050 Hz
#   b0 c6 ee b0 00 ee b0 ff ee b0 0f ee    C6h 00h FFh 0Fh: 8-bit auto-initialised output,
#                                          4096 bytes a block: it plays until told to stop
#   ba f8 03  b0 53 ee    mov dx, 3F8h ; out dx, 'S'   ; a letter out of the serial port
#   f4 eb fd              hlt ; jmp back to the hlt
# Without sound: cli, the letter 'Q' out of the serial port, hlt.
SOUND="fa ba 26 02 b0 01 ee b0 00 ee b0 05 e6 0a b0 00 e6 0c b0 59 e6 0b b0 00 e6 02 b0 00 e6 02
b0 01 e6 83 b0 ff e6 03 b0 0f e6 03 b0 01 e6 0a ba 2c 02 b0 d1 ee b0 41 ee b0 56 ee b0 22 ee
b0 c6 ee b0 00 ee b0 ff ee b0 0f ee ba f8 03 b0 53 ee f4 eb fd"
SILENT="fa ba f8 03 b0 51 ee f4 eb fd"

write_disk() {  # $1 = the program's bytes, $2 = the file
    : > "$2"
    count=0
    for byte in $1; do
        # shellcheck disable=SC2059
        printf "\\$(printf '%03o' "0x$byte")" >> "$2"
        count=$((count + 1))
    done
    while [ "$count" -lt 510 ]; do
        printf '\000' >> "$2"
        count=$((count + 1))
    done
    printf '\125\252' >> "$2"       # 55h AAh: "this disk can be started from"
}

monitor() {  # one command to QEMU's monitor, its answer on standard output
    printf '%s\n' "$1" | socat -t 1 - "UNIX-CONNECT:$DIR/monitor.sock" 2>/dev/null | tr -d '\r'
}

main_thread_share() {  # per cent of one processor core that QEMU's main thread used, over 2 s
    stat=/proc/$QEMU_PID/task/$QEMU_PID/stat
    before=$(awk '{print $14 + $15}' "$stat") || return 1
    sleep 2
    after=$(awk '{print $14 + $15}' "$stat") || return 1
    echo $(((after - before) * 100 / (2 * $(getconf CLK_TCK))))
}

dma_count() {  # what is left of the block that DMA channel 1 is moving (two reads: low, high byte)
    low=$(monitor "i/b 0x03" | sed -n 's/^port.*= *0x//p' | tail -1)
    high=$(monitor "i/b 0x03" | sed -n 's/^port.*= *0x//p' | tail -1)
    echo "$high$low"
}

peer() {  # the other end of the serial port's socket: takes one connection, keeps it and
          # writes what the guest sends to a file (-u: one way, or the file's end would end it)
    rm -f "$DIR/line.sock"
    socat -u "UNIX-LISTEN:$DIR/line.sock" "OPEN:$DIR/serial.out,creat,append" 2>/dev/null &
    PEER_PID=$!
    tries=0
    until [ -S "$DIR/line.sock" ] || [ "$tries" -ge 50 ]; do sleep 0.1; tries=$((tries + 1)); done
}

start_qemu() {  # $1 = sound or silent, $2 = the serial port's -chardev option
    if [ "$1" = sound ]; then write_disk "$SOUND" "$DIR/disk.img"; else write_disk "$SILENT" "$DIR/disk.img"; fi
    rm -f "$DIR/monitor.sock" "$DIR/qemu.err"
    "$QEMU" -accel "$ACCEL" -machine pc -m 16 -nodefaults -display none \
        -audiodev none,id=snd -device sb16,audiodev=snd \
        -drive "file=$DIR/disk.img,format=raw,if=ide" -boot c \
        -chardev "$2" -serial chardev:line \
        -monitor "unix:$DIR/monitor.sock,server=on,wait=off" 2> "$DIR/qemu.err" &
    QEMU_PID=$!
    tries=0
    until [ -S "$DIR/monitor.sock" ] || [ "$tries" -ge 100 ]; do
        kill -0 "$QEMU_PID" 2>/dev/null || break
        sleep 0.1
        tries=$((tries + 1))
    done
    if ! kill -0 "$QEMU_PID" 2>/dev/null || [ ! -S "$DIR/monitor.sock" ]; then
        echo "QEMU did not start: $(tr '\n' ' ' < "$DIR/qemu.err")" >&2
        exit 2
    fi
    sleep 4                         # the BIOS, then the 512-byte program
}

playing() {  # says whether the card is playing: the DMA channel's count must be moving
    first=$(dma_count)
    sleep 0.3
    second=$(dma_count)
    echo "  DMA channel 1, bytes left of the block: ${first}h, a moment later ${second}h"
    [ -n "$first" ] && [ "$first" != "$second" ]
}

status=0
verdict() {  # $1 = case, $2 = expected (fault or healthy), $3 = seen (fault or healthy)
    if [ "$2" = "$3" ]; then
        echo "  RESULT $1: $3, as expected"
    else
        echo "  RESULT $1: $3, NOT as expected ($2)"
        status=1
    fi
}

reconnect_case() {  # $1 = case name, $2 = sound or silent, $3 = connect or listen, $4 = expected
    echo "== $1 ($QEMU, $ACCEL)"
    : > "$DIR/serial.out"
    if [ "$3" = connect ]; then
        peer
        start_qemu "$2" "socket,id=line,path=$DIR/line.sock,reconnect-ms=1000"
    else
        start_qemu "$2" "socket,id=line,path=$DIR/line.sock,server=on,wait=off"
        socat -u "UNIX-CONNECT:$DIR/line.sock" "OPEN:$DIR/serial.out,creat,append" 2>/dev/null &
        PEER_PID=$!
        sleep 1
    fi
    if [ "$2" = sound ] && ! playing; then echo "  the sound card is not playing: cannot check" >&2; exit 2; fi
    echo "  before: $(monitor 'info chardev' | grep '^line:'); main thread $(main_thread_share) %"
    kill "$PEER_PID" 2>/dev/null    # the other end goes away ...
    wait "$PEER_PID" 2>/dev/null
    sleep 0.5
    if [ "$3" = connect ]; then     # ... and comes back
        peer
    else
        socat -u "UNIX-CONNECT:$DIR/line.sock" "OPEN:$DIR/serial.out,creat,append" 2>/dev/null &
        PEER_PID=$!
    fi
    sleep 5
    line=$(monitor 'info chardev' | grep '^line:')
    share=$(main_thread_share)
    echo "  after:  $line; main thread $share %"
    case "$line" in
        *disconnected:*) if [ "$share" -ge 50 ]; then seen=fault; else seen="not connected, but not busy"; fi ;;
        *) if [ "$share" -ge 50 ]; then seen="connected, but busy"; else seen=healthy; fi ;;
    esac
    verdict "$1" "$4" "$seen"
    tidy
}

migrate_case() {  # $1 = case name, $2 = sound or silent, $3 = expected
    echo "== $1 ($QEMU, $ACCEL)"
    start_qemu "$2" "null,id=line"
    if [ "$2" = sound ] && ! playing; then echo "  the sound card is not playing: cannot check" >&2; exit 2; fi
    echo "  before: main thread $(main_thread_share) %"
    # Something that takes the migration stream and throws it away.
    socat -u "UNIX-LISTEN:$DIR/migrate.sock" OPEN:/dev/null 2>/dev/null &
    PEER_PID=$!
    tries=0
    until [ -S "$DIR/migrate.sock" ] || [ "$tries" -ge 50 ]; do sleep 0.1; tries=$((tries + 1)); done
    monitor "migrate -d unix:$DIR/migrate.sock" >/dev/null
    sleep 6
    state=$(monitor 'info migrate' | sed -n 's/^Status:[[:space:]]*//p; s/^Migration status:[[:space:]]*//p' | head -1)
    share=$(main_thread_share)
    echo "  after:  migration status \"$state\"; main thread $share %"
    case "$state" in
        completed*) if [ "$share" -ge 50 ]; then seen="completed, but busy"; else seen=healthy; fi ;;
        *) if [ "$share" -ge 50 ]; then seen=fault; else seen="not completed, but not busy"; fi ;;
    esac
    verdict "$1" "$3" "$seen"
    tidy
}

echo "$("$QEMU" --version | head -1)"
for name in "$@"; do
    case "$name" in
        reconnect-sound) reconnect_case "$name" sound connect fault ;;
        reconnect-silent) reconnect_case "$name" silent connect healthy ;;
        listen-sound) reconnect_case "$name" sound listen healthy ;;
        migrate-sound) migrate_case "$name" sound fault ;;
        migrate-silent) migrate_case "$name" silent healthy ;;
        *) echo "no such case: $name" >&2; exit 2 ;;
    esac
done
exit $status
