#!/usr/bin/env python3
"""Check a QEMU for a fault that stops it when the other end of a serial socket goes away.

Why: in tablet mode the relay is the other end of the guest's serial port. Measured on QEMU
11.1 with a Windows 95 guest: when QEMU is the side that connects to the socket (and connects
again, "reconnect-ms"), and the other end goes away while the guest plays sound through a Sound
Blaster, QEMU never finishes connecting again. Its main thread then uses a whole processor core
and the guest stands still until it is reset. A QEMU that listens on the socket does not do
this, and that is why the relay has SMOOTH_TABLET_CONNECT. This script repeats the measurement
on your QEMU, without a guest system.

What it does: for each of five cases it starts a throw-away QEMU (software emulation, 16 MB, no
network, no display) whose only disk holds a 512-byte program. The program makes the emulated
Sound Blaster 16 play (or not), sends one letter out of the serial port and halts. The script is
the other end of that serial port. QEMU is started paused and let go once the two are connected,
so the letter cannot go out before there is anyone to hear it. When the letter has arrived the
script hangs up, comes back or stays away, and a few seconds later asks QEMU whether the serial
line is connected and reads how much processor time QEMU's main thread uses.

    python3 tools/check_qemu_reconnect.py [--qemu PROGRAM]

It prints one line per case and then says whether the fault was seen. It ends with status 0 when
it was not seen, 1 when it was, and 2 when the check could not be run. Takes under a minute.

Needs Linux (it reads /proc) and a QEMU for PCs, version 9.2 or newer, that has the sb16 sound
card. (9.2 is where the option "reconnect-ms" came in. An older QEMU refuses it; the script then
says what QEMU said and ends with status 2.) Run it as an ordinary user. It listens on nothing but
Unix sockets in a temporary folder of its own, which it removes; the QEMUs it started are ended,
also when the script itself is ended from outside (SIGTERM) or with Ctrl-C.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import traceback
from types import FrameType
from typing import Callable, Dict, IO, List, NamedTuple, Optional

# Seconds a started QEMU gets to offer its control socket, and the guest program to send its letter.
START_TIMEOUT = 30.0
# Seconds the guest program runs before the other end goes away, and seconds the other end is away.
RUN = 1.0
AWAY = 0.4
# Seconds a QEMU that connects gets to come back to an other end that is listening again.
RETURN_TIMEOUT = 10.0
# Seconds between the other end going away (and coming back) and the look at QEMU.
SETTLE = 4.0
# Seconds over which the main thread's processor time is read.
WATCH = 2.0
# A main thread that uses more than this part of a core counts as stuck. Healthy is a few percent.
STUCK = 0.5
# The letters the guest program sends: the sound card was started, or left alone.
PLAYING, SILENT = b"S", b"Q"


class Case(NamedTuple):
    """One way of wiring the serial socket, and what happens to its other end."""

    text: str
    # True: QEMU listens and the other end connects. False: QEMU connects to the other end.
    qemu_listens: bool
    # For a QEMU that connects: whether it is told to connect again (reconnect-ms).
    again: bool
    # Whether the guest program makes the sound card play.
    sound: bool
    # Whether the other end comes back after it went away.
    comes_back: bool


class Outcome(NamedTuple):
    """What was read from QEMU a few seconds after the other end went away."""

    connected: bool
    # Part of one processor core that QEMU's main thread used.
    share: float


CASES = (
    Case("QEMU connects and re-connects, no sound, other end restarted", False, True, False, True),
    Case("QEMU connects and re-connects, sound, other end restarted", False, True, True, True),
    Case("QEMU connects and re-connects, sound, other end gone", False, True, True, False),
    Case("QEMU connects once, sound, other end gone", False, False, True, False),
    Case("QEMU listens, sound, other end restarted", True, False, True, True),
)


class CannotRun(Exception):
    """The check could not be made: QEMU did not start, or did not do what the check needs."""


def boot_program(sound: bool) -> bytes:
    """The 512 bytes QEMU starts from the disk: play or not, send a letter, halt.

    With sound it resets a Sound Blaster 16 at port 220h, sets up DMA channel 1 for a block of
    4096 bytes that repeats, and tells the card to play it at 22050 Hz, again and again. The
    card then keeps asking for more for as long as the machine runs, which is all the check
    needs: what is played (whatever is in memory) does not matter and nobody hears it.
    """
    code = bytes([0xFA])                                    # cli
    if sound:
        code += bytes([0xBA, 0x26, 0x02])                   # mov dx, 226h: the card's reset port
        code += out_dx(1) + out_dx(0)
        # DMA channel 1: mask it, reset the byte order, mode "repeat, memory to card".
        code += out_port(0x0A, 0x05) + out_port(0x0C, 0x00) + out_port(0x0B, 0x59)
        # Address 0 in page 1, 4096 bytes, then unmask.
        code += out_port(0x02, 0x00) + out_port(0x02, 0x00) + out_port(0x83, 0x01)
        code += out_port(0x03, 0xFF) + out_port(0x03, 0x0F) + out_port(0x0A, 0x01)
        code += bytes([0xBA, 0x2C, 0x02])                   # mov dx, 22Ch: the card's commands
        # Speaker on; 22050 Hz; play 8-bit sound, repeating, 4096 bytes a block.
        for value in (0xD1, 0x41, 0x56, 0x22, 0xC6, 0x00, 0xFF, 0x0F):
            code += out_dx(value)
    code += bytes([0xBA, 0xF8, 0x03])                       # mov dx, 3F8h: the serial port
    code += out_dx((PLAYING if sound else SILENT)[0])
    code += bytes([0xF4, 0xEB, 0xFD])                       # hlt, and back to it
    return code + bytes(510 - len(code)) + b"\x55\xAA"


def out_port(port: int, value: int) -> bytes:
    """Machine code for: put a value into AL and send it to a port below 256."""
    return bytes([0xB0, value, 0xE6, port])


def out_dx(value: int) -> bytes:
    """Machine code for: put a value into AL and send it to the port whose number is in DX."""
    return bytes([0xB0, value, 0xEE])


def chardev_option(case: Case, path: str) -> str:
    """QEMU's -chardev option for the serial socket of a case."""
    if case.qemu_listens:
        return "socket,id=line,path=%s,server=on,wait=off" % path
    if case.again:
        return "socket,id=line,path=%s,reconnect-ms=1000" % path
    return "socket,id=line,path=%s" % path


def main_thread_share(pid: int, seconds: float) -> float:
    """The part of one processor core that a process's main thread uses over the next seconds."""
    before = thread_ticks(pid)
    time.sleep(seconds)
    return (thread_ticks(pid) - before) / os.sysconf("SC_CLK_TCK") / seconds


def thread_ticks(pid: int) -> int:
    """Processor time a process's main thread has used so far, in the kernel's clock ticks."""
    with open("/proc/%d/task/%d/stat" % (pid, pid)) as stat_file:
        # The fields after the name, which is in brackets and may hold spaces.
        fields = stat_file.read().rsplit(")", 1)[1].split()
    return int(fields[11]) + int(fields[12])


class Control:
    """QEMU's control socket (QMP): one question, one answer."""

    def __init__(self, path: str) -> None:
        """Connect and go through QMP's greeting."""
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.settimeout(START_TIMEOUT)
        self.sock.connect(path)
        self.lines: IO[str] = self.sock.makefile("rw")
        json.loads(self.lines.readline())
        self.ask("qmp_capabilities")

    def ask(self, command: str) -> object:
        """Send a command without arguments and hand back what QEMU returns for it."""
        self.lines.write(json.dumps({"execute": command}) + "\n")
        self.lines.flush()
        while True:
            line = self.lines.readline()
            if not line:
                raise CannotRun("QEMU closed its control socket")
            answer: Dict[str, object] = json.loads(line)
            if "return" in answer:
                return answer["return"]
            if "error" in answer:
                raise CannotRun("QEMU refused %s: %s" % (command, answer["error"]))

    def line_connected(self) -> bool:
        """Whether QEMU says its serial socket ("line") has another end right now."""
        devices = self.ask("query-chardev")
        assert isinstance(devices, list)
        for device in devices:
            if device["label"] == "line":
                return not str(device["filename"]).startswith("disconnected:")
        raise CannotRun("QEMU does not list the serial socket")

    def close(self) -> None:
        """Hang up. That QEMU has gone already, with a command still unsent, is no error."""
        quietly(self.lines.close)
        quietly(self.sock.close)


def listen_at(path: str) -> socket.socket:
    """A Unix socket that listens at path, replacing a file an earlier one left there."""
    if os.path.exists(path):
        os.unlink(path)
    listener = socket.socket(socket.AF_UNIX)
    listener.bind(path)
    listener.listen(1)
    return listener


def wait_for_file(path: str, process: "subprocess.Popen[bytes]") -> None:
    """Wait until QEMU has created a socket file; give up when QEMU ends or time is up."""
    deadline = time.monotonic() + START_TIMEOUT
    while not os.path.exists(path):
        if process.poll() is not None:
            raise CannotRun("QEMU ended before it created %s" % os.path.basename(path))
        if time.monotonic() > deadline:
            raise CannotRun("QEMU did not create %s" % os.path.basename(path))
        time.sleep(0.05)


def has_ended(process: "subprocess.Popen[bytes]") -> bool:
    """Whether a QEMU has ended by itself; one that is just ending gets half a second for it."""
    try:
        process.wait(0.5)
    except subprocess.TimeoutExpired:
        return False
    return True


def said_by(process: "subprocess.Popen[bytes]") -> str:
    """What an ended QEMU wrote to standard error, as one line."""
    assert process.stderr is not None
    return " ".join(process.stderr.read().decode("utf-8", "replace").split()) or "(nothing said)"


def quietly(close: Callable[[], None]) -> None:
    """Close something whose other end may be gone already, which is no error here."""
    try:
        close()
    except OSError:
        pass


def other_end(path: str, listener: Optional[socket.socket], patience: float) -> socket.socket:
    """The script's end of the serial line: taken from its listener, or made to QEMU's socket.

    A QEMU that connects gets patience seconds to do so.
    """
    if listener is not None:
        listener.settimeout(patience)
        return listener.accept()[0]
    port = socket.socket(socket.AF_UNIX)
    port.settimeout(START_TIMEOUT)
    port.connect(path)
    return port


def run_case(qemu: str, case: Case, folder: str) -> Outcome:
    """Start a QEMU for one case, take its serial line's other end away, and read the result.

    Whatever goes wrong on the way is passed on as CannotRun. When QEMU has ended by itself, what
    it wrote is the reason given: a QEMU without the sound card, for one, creates its control
    socket first and says so afterwards. The QEMU is ended before this returns, whichever way.
    """
    path = os.path.join(folder, "line.sock")
    control_path = os.path.join(folder, "control.sock")
    image = os.path.join(folder, "boot.img")
    process: Optional["subprocess.Popen[bytes]"] = None
    listener: Optional[socket.socket] = None
    control: Optional[Control] = None
    port: Optional[socket.socket] = None
    try:
        for left in (path, control_path):
            if os.path.exists(left):
                os.unlink(left)
        with open(image, "wb") as disk:
            disk.write(boot_program(case.sound))
            disk.truncate(1024 * 1024)
        listener = None if case.qemu_listens else listen_at(path)
        process = subprocess.Popen(
            [qemu, "-accel", "tcg", "-machine", "pc", "-m", "16", "-nodefaults",
             "-display", "none", "-S", "-audiodev", "none,id=snd", "-device", "sb16,audiodev=snd",
             "-drive", "file=%s,format=raw,if=ide" % image, "-boot", "c",
             "-chardev", chardev_option(case, path), "-serial", "chardev:line",
             "-qmp", "unix:%s,server=on,wait=off" % control_path],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        wait_for_file(control_path, process)
        if case.qemu_listens:
            wait_for_file(path, process)
        control = Control(control_path)
        port = other_end(path, listener, START_TIMEOUT)
        port.settimeout(START_TIMEOUT)
        # QEMU was started paused (-S): only now does the guest program run and send its letter.
        control.ask("cont")
        letter = port.recv(1)
        if letter != (PLAYING if case.sound else SILENT):
            raise CannotRun("the guest program did not report in (got %r)" % letter)
        time.sleep(RUN)
        port.close()
        port = None
        if listener is not None:
            listener.close()
            os.unlink(path)
            listener = None
        if case.comes_back:
            time.sleep(AWAY)
            listener = None if case.qemu_listens else listen_at(path)
            try:
                port = other_end(path, listener, RETURN_TIMEOUT)
            except socket.timeout:
                # QEMU did not come back to a listening other end. The readings will say so.
                port = None
        time.sleep(SETTLE)
        share = main_thread_share(process.pid, WATCH)
        return Outcome(control.line_connected(), share)
    except (CannotRun, OSError, ValueError) as error:
        if process is not None and has_ended(process):
            raise CannotRun("QEMU ended by itself (status %d): %s" % (
                process.returncode, said_by(process)))
        if isinstance(error, CannotRun):
            raise
        raise CannotRun("%s: %s" % (type(error).__name__, error))
    finally:
        if process is not None:
            process.kill()
            process.wait()
            assert process.stderr is not None
            process.stderr.close()
        if control is not None:
            control.close()
        if port is not None:
            quietly(port.close)
        if listener is not None:
            quietly(listener.close)


def fault_seen(case: Case, outcome: Outcome) -> bool:
    """Whether an outcome shows the fault: QEMU stuck, or not connected to an end that is there."""
    return outcome.share > STUCK or (case.comes_back and not outcome.connected)


def describe(outcome: Outcome) -> str:
    """One outcome in words, for the table."""
    line = "connected" if outcome.connected else "not connected"
    return "%-13s  main thread %3.0f %%" % (line, 100 * outcome.share)


def version_of(qemu: str) -> str:
    """The first line of what QEMU says about its version."""
    try:
        said = subprocess.run(
            [qemu, "--version"], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, timeout=START_TIMEOUT)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise CannotRun("cannot run %s: %s" % (qemu, error))
    lines = said.stdout.decode("utf-8", "replace").splitlines()
    if said.returncode != 0 or not lines:
        raise CannotRun("%s --version gave no answer" % qemu)
    return lines[0]


def check(qemu: str) -> List[bool]:
    """Run every case, print a line for each, and hand back which of them showed the fault."""
    print(version_of(qemu), flush=True)
    folder = tempfile.mkdtemp(prefix="qemu-reconnect-")
    if "," in folder:
        shutil.rmtree(folder, True)
        raise CannotRun("the temporary folder's name has a comma, which QEMU's options forbid")
    seen: List[bool] = []
    try:
        for case in CASES:
            outcome = run_case(qemu, case, folder)
            seen.append(fault_seen(case, outcome))
            print("%-62s %s%s" % (case.text, describe(outcome), "  <- the fault" * seen[-1]),
                  flush=True)
    finally:
        shutil.rmtree(folder, True)
    return seen


def ended_from_outside(_number: int, _frame: Optional[FrameType]) -> None:
    """On SIGTERM: leave by the usual way out, so that the QEMU and the folder are cleared up."""
    sys.exit(2)


def main() -> int:
    """Read the options, run the check and say what it found.

    Status 1 means "the fault was seen" and nothing else: whatever stops the check is status 2.
    """
    options = argparse.ArgumentParser(
        description="Check a QEMU for a fault that stops it when a serial socket's other end "
                    "goes away while the guest plays sound.")
    options.add_argument(
        "--qemu", default="qemu-system-i386",
        help="the QEMU to check (default: qemu-system-i386 from the search path)")
    chosen = options.parse_args()
    usual = signal.signal(signal.SIGTERM, ended_from_outside)
    try:
        seen = check(chosen.qemu)
    except (CannotRun, OSError) as error:
        print("check_qemu_reconnect: %s" % error, file=sys.stderr)
        return 2
    except Exception:
        traceback.print_exc()
        return 2
    finally:
        signal.signal(signal.SIGTERM, usual)
    if not any(seen):
        print("The fault was not seen with this QEMU.")
        return 0
    print("The fault was seen with this QEMU. For the relay's tablet mode, let QEMU listen")
    print("(server=on,wait=off) and give the relay SMOOTH_TABLET_CONNECT: see the README.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
