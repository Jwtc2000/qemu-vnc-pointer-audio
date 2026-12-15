#!/bin/bash
# Runs the steps of docs/qemu-bug-report.md as that page gives them, and says whether QEMU
# did what the page says it does.
#
#   bash tools/qemu_report_steps.sh [-q QEMU] [-a ACCEL] [-r PAGE] [-t] [CASE ...]
#
# The page is the text of a report to the QEMU project about the fault described under
# "Which side listens" in the README. Its steps are commands in blocks marked "sh". This
# script takes those blocks out of the page and runs them, unchanged, in a temporary folder:
# nothing here repeats them, so a mistake in the page's steps would show here.
#
# CASE is one or more of these (default: all four):
#   reconnect-sound   the page's five steps, and after them its step that ends the playback
#   reconnect-silent  the same five steps without step 3, which starts the sound
#   migrate-sound     the page's outgoing migration, with the sound started
#   migrate-silent    the same without the sound
#
#   -q QEMU   the emulator to start where the page says "qemu-system-i386": a path or a name
#   -a ACCEL  also give QEMU "-accel ACCEL" (the page's command line names none)
#   -r PAGE   the page to read (default: docs/qemu-bug-report.md of this repository)
#   -t        also give QEMU -trace 'qio_task_thread_*' and count what it printed. This is the
#             one thing the script then adds to the page's command line
#
# With HOLD=seconds in the environment, the stuck QEMU of reconnect-sound is kept that long
# before the playback is ended, and its process id is printed, for a debugger.
#
# Needs Linux, bash, socat and awk. Status: 0 = every case went as the page says, 1 = one did
# not (on a QEMU without the fault: the two cases with sound), 2 = could not run.
set -u
QEMU=qemu-system-i386
ACCEL=
TRACE=
PAGE=$(cd "$(dirname "$0")/.." && pwd)/docs/qemu-bug-report.md
while getopts q:a:r:t option; do
    case $option in
        q) QEMU=$OPTARG ;;
        a) ACCEL=$OPTARG ;;
        r) PAGE=$OPTARG ;;
        t) TRACE=yes ;;
        *) echo "usage: bash $0 [-q QEMU] [-a ACCEL] [-r PAGE] [-t] [CASE ...]" >&2; exit 2 ;;
    esac
done
shift $((OPTIND - 1))
[ $# -gt 0 ] || set -- reconnect-sound reconnect-silent migrate-sound migrate-silent
command -v socat > /dev/null || { echo "socat is needed and was not found" >&2; exit 2; }
QEMU=$(command -v "$QEMU") || { echo "no such QEMU: $QEMU" >&2; exit 2; }
[ -r "$PAGE" ] || { echo "cannot read the page: $PAGE" >&2; exit 2; }
TOP=$(mktemp -d) || exit 2
trap 'rm -rf "$TOP"' EXIT

# The page's blocks, one file each: step1 to step5, migrate1 and migrate2, end1.
awk -v dir="$TOP" '
    !inside && /^#/                                         { part = "" }
    !inside && /^## Steps to reproduce/                     { part = "step"; n = 0 }
    !inside && /^### The same with an outgoing migration/   { part = "migrate"; n = 0 }
    !inside && /^### It ends when the playback ends/        { part = "end"; n = 0 }
    !inside && /^```sh$/ && part != ""  { n++; file = dir "/" part n; inside = 1; next }
    /^```/                              { inside = 0 }
    inside                              { print > file }
' "$PAGE"
for block in step1 step2 step3 step4 step5 migrate1 migrate2 end1; do
    [ -s "$TOP/$block" ] || { echo "the page has no block for $block" >&2; exit 2; }
done
for block in step6 migrate3 end2; do
    [ ! -e "$TOP/$block" ] || { echo "the page has a block this script does not know: $block" >&2; exit 2; }
done

EXTRA=()
[ -z "$ACCEL" ] || EXTRA+=(-accel "$ACCEL")
[ -z "$TRACE" ] || EXTRA+=(-trace 'qio_task_thread_*')

# The page starts "qemu-system-i386 ... &" and notes the process id. Here that name is this
# function, which becomes the QEMU under test, so the id the page notes is QEMU's own.
qemu-system-i386() {
    exec "$QEMU" "$@" ${EXTRA[@]+"${EXTRA[@]}"} 2> qemu-stderr.txt
}

main_thread_share() {  # per cent of one processor core used by QEMU's main thread, over 2 s
    local stat=/proc/$QEMU_PID/task/$QEMU_PID/stat before after
    before=$(awk '{print $14 + $15}' "$stat")
    sleep 2
    after=$(awk '{print $14 + $15}' "$stat")
    echo $(((after - before) * 100 / (2 * $(getconf CLK_TCK))))
}
count() {  # how often QEMU printed a trace point
    grep -c "^$1 " qemu-stderr.txt
}
counts() {  # the three counts that matter, when QEMU was asked to trace (-t)
    [ -n "$TRACE" ] || return 0
    echo "  background connections$1: $(count qio_task_thread_start) started," \
         "$(count qio_task_thread_source_attach) handed to the main loop," \
         "$(count qio_task_thread_result) taken by it"
}
show() {  # what a block of the page printed, set in
    printf '%s\n' "$1" | tr -d '\r' | sed 's/^/      /'
}
started() {  # QEMU is running and its monitor is there
    kill -0 "$QEMU_PID" 2> /dev/null && [ -S monitor.sock ] && return 0
    echo "  QEMU did not start: $(head -n 3 qemu-stderr.txt 2> /dev/null)"
    return 1
}
verdict() {  # name, what was seen, what the page says
    if [ "$2" = "$3" ]; then
        echo "  RESULT $1: $2, as the page says"
        return 0
    fi
    echo "  RESULT $1: $2, NOT as the page says ($3)"
    return 1
}

run_case() {  # one case, in a folder of its own; run in a subshell
    local name=$1 kind=${1%%-*} sound=${1##*-} out line status share seen says
    cd "$(mktemp -d -p "$TOP")" || exit 2
    QEMU_PID=
    LISTENER=
    trap 'kill -9 $QEMU_PID $LISTENER 2> /dev/null' EXIT
    says=healthy
    [ "$sound" = sound ] && says=fault
    echo "== $name ($("$QEMU" --version | head -n 1)${ACCEL:+, $ACCEL})"
    if [ "$kind" = reconnect ]; then
        . "$TOP/step1"
        . "$TOP/step2"
        started || exit 2
        [ "$sound" = silent ] || . "$TOP/step3" > /dev/null
        . "$TOP/step4"
        out=$(. "$TOP/step5")
        echo "  the page's step 5 printed:"
        show "$out"
        line=$(printf '%s\n' "$out" | tr -d '\r' | grep '^line:')
        share=$(main_thread_share)
        echo "  main thread, measured over 2 s: $share %"
        counts ""
        seen=unclear
        case $line in
            *disconnected:*) [ "$share" -lt 50 ] || seen=fault ;;
            line:*) [ "$share" -ge 50 ] || seen=healthy ;;
        esac
        verdict "$name" "$seen" "$says" || exit 1
        [ "$seen" = fault ] || exit 0
        if [ -n "$TRACE" ]; then
            echo "  the lines of QEMU's trace points so far:"
            show "$(grep '^qio_task_thread_' qemu-stderr.txt)"
        fi
        if [ -n "${HOLD:-}" ]; then
            echo "  QEMU's process id: $QEMU_PID (kept for $HOLD s)"
            sleep "$HOLD"
            out=$(. "$TOP/step5")
            echo "  after $HOLD s more, the page's step 5 printed:"
            show "$out"
            echo "  main thread, measured over 2 s: $(main_thread_share) %"
            counts ""
        fi
        out=$(. "$TOP/end1")
        echo "  the page's step that ends the playback printed:"
        show "$out"
        line=$(printf '%s\n' "$out" | tr -d '\r' | grep '^line:')
        share=$(main_thread_share)
        echo "  main thread, measured over 2 s: $share %"
        counts " by now"
        seen=unclear
        case $line in
            *disconnected:*) [ "$share" -lt 50 ] || seen=fault ;;
            line:*) [ "$share" -ge 50 ] || seen=healthy ;;
        esac
        verdict "$name, playback ended" "$seen" healthy || exit 1
    elif [ "$kind" = migrate ]; then
        . "$TOP/migrate1"
        started || exit 2
        [ "$sound" = silent ] || . "$TOP/step3" > /dev/null
        out=$(. "$TOP/migrate2")
        echo "  the page's migration step printed:"
        show "$out"
        status=$(printf '%s\n' "$out" | tr -d '\r' | sed -n 's/^Status:[[:space:]]*//p' | head -n 1)
        share=$(main_thread_share)
        echo "  main thread, measured over 2 s: $share %"
        counts ""
        seen=unclear
        case $status in
            setup) [ "$share" -lt 50 ] || seen=fault ;;
            completed) [ "$share" -ge 50 ] || seen=healthy ;;
        esac
        verdict "$name" "$seen" "$says" || exit 1
    else
        echo "  no such case: $name"
        exit 2
    fi
    exit 0
}

echo "page: $PAGE"
worst=0
for name in "$@"; do
    (run_case "$name") 2> "$TOP/stderr.txt"
    status=$?
    [ "$status" -le "$worst" ] || worst=$status
    [ "$status" != 2 ] || sed 's/^/  /' "$TOP/stderr.txt"
done
exit "$worst"
