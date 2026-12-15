"""A stand-in for QEMU, for the tests of tools/check_qemu_reconnect.py.

It takes the options that script gives a real QEMU and does the little the script looks at: it
offers a control socket that answers "query-chardev", it is one end of a serial line on a Unix
socket (the end that connects or the end that listens, as its options say), and it sends the
letter that the 512-byte program on its disk would send out of the serial port. Started paused
(-S), it keeps the letter until it is told to go on ("cont"), and the letter is lost when nobody
is on the serial line by then, as with a real QEMU.

What it does when the other end of the serial line goes away is set by the environment variable
FAKE_QEMU:

    (unset)      a healthy QEMU: one that was told to connect again does, one that listens takes
                 the next connection
    faulty       the fault the script looks for: when the program plays sound and the options
                 say to connect again, it connects, never says that it is connected, and its
                 main thread works without a pause from then on
    stays-away   it does not connect again at all, and stays calm
    ends         it creates its control socket, says a line and ends, as a QEMU without the
                 sound card does

With --version it prints one line and ends.
"""
from __future__ import annotations

import json
import os
import socket
import sys
import threading
import time
from typing import Dict, List, Optional

# The machine code that precedes the letter: "mov dx, 3F8h" and "mov al, ...".
BEFORE_THE_LETTER = bytes([0xBA, 0xF8, 0x03, 0xB0])
PLAYING = b"S"


def option(arguments: List[str], name: str) -> str:
    """The value that follows an option such as -chardev on the command line."""
    return arguments[arguments.index(name) + 1]


def settings(value: str) -> Dict[str, str]:
    """An option value such as "socket,id=line,path=/x,server=on" as names and their values."""
    found: Dict[str, str] = {}
    for part in value.split(","):
        name, _equals, text = part.partition("=")
        found[name] = text
    return found


def control_name(value: str) -> str:
    """The path in a -qmp value such as "unix:/x/control.sock,server=on,wait=off"."""
    return value.split(",")[0][len("unix:"):]


def letter_on(image: str) -> bytes:
    """The letter that the program at the start of a disk image sends out of the serial port."""
    with open(image, "rb") as disk:
        program = disk.read(512)
    at = program.index(BEFORE_THE_LETTER) + len(BEFORE_THE_LETTER)
    return program[at:at + 1]


class FakeQemu:
    """The serial line and the control socket of a pretend QEMU."""

    def __init__(self, arguments: List[str], manner: str) -> None:
        """Read the options; nothing is opened yet."""
        line = settings(option(arguments, "-chardev"))
        self.path = line["path"]
        self.listens = line.get("server") == "on"
        self.again = "reconnect-ms" in line
        self.letter = letter_on(settings(option(arguments, "-drive"))["file"])
        self.control_path = control_name(option(arguments, "-qmp"))
        self.manner = manner
        self.connected = False
        # Set while the guest runs: from the start, or with -S from the command "cont".
        self.running = threading.Event()
        if "-S" not in arguments:
            self.running.set()
        # Set once the serial line has had its first connection.
        self.met = threading.Event()
        # Whether somebody was on the serial line when the guest was let run.
        self.heard = True
        # Set when the main thread is to work without a pause.
        self.stuck = threading.Event()

    def run(self) -> None:
        """Offer the control socket, look after the serial line, and never return."""
        control = socket.socket(socket.AF_UNIX)
        control.bind(self.control_path)
        control.listen(1)
        threading.Thread(target=self.answer, args=(control,), daemon=True).start()
        threading.Thread(target=self.serial_line, daemon=True).start()
        while True:
            if not self.stuck.is_set():
                time.sleep(0.02)

    def answer(self, control: socket.socket) -> None:
        """Answer the commands of whoever connects to the control socket."""
        asker, _address = control.accept()
        lines = asker.makefile("rw")
        lines.write(json.dumps({"QMP": {"version": {}, "capabilities": []}}) + "\n")
        lines.flush()
        for line in lines:
            reply: object = {}
            command = json.loads(line)["execute"]
            if command == "cont" and not self.running.is_set():
                # A connection that is being made at this moment still counts.
                self.heard = self.met.wait(0.2)
                self.running.set()
            if command == "query-chardev":
                state = "" if self.connected else "disconnected:"
                reply = [{"label": "line", "filename": state + "unix:" + self.path}]
            lines.write(json.dumps({"return": reply}) + "\n")
            lines.flush()

    def serial_line(self) -> None:
        """Be one end of the serial line for as long as the manner says."""
        listener: Optional[socket.socket] = None
        if self.listens:
            listener = socket.socket(socket.AF_UNIX)
            listener.bind(self.path)
            listener.listen(1)
        faulty = self.manner == "faulty" and self.letter == PLAYING and self.again
        first = True
        while True:
            port = self.meet(listener)
            if not self.stuck.is_set():
                self.connected = True
            if first:
                # The guest's program sends its letter once, when the guest is let run.
                self.met.set()
                self.running.wait()
                if self.heard:
                    port.sendall(self.letter)
                first = False
            while port.recv(4096):
                pass
            self.connected = False
            port.close()
            if faulty:
                self.stuck.set()
            if not self.listens and (not self.again or self.manner == "stays-away"):
                return

    def meet(self, listener: Optional[socket.socket]) -> socket.socket:
        """The next connection of the serial line: taken from the listener, or made."""
        if listener is not None:
            return listener.accept()[0]
        while True:
            port = socket.socket(socket.AF_UNIX)
            try:
                port.connect(self.path)
            except OSError:
                port.close()
                time.sleep(0.05)
                continue
            return port


def main() -> int:
    """Do what the manner in FAKE_QEMU says with the options of a real QEMU."""
    arguments = sys.argv[1:]
    if arguments == ["--version"]:
        print("QEMU emulator version 0.0.0 (a stand-in for tests)")
        return 0
    manner = os.environ.get("FAKE_QEMU", "")
    if manner == "ends":
        left_behind = socket.socket(socket.AF_UNIX)
        left_behind.bind(control_name(option(arguments, "-qmp")))
        left_behind.listen(1)
        print("fake_qemu: 'sb16' is not a valid device model name", file=sys.stderr)
        return 1
    FakeQemu(arguments, manner).run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
