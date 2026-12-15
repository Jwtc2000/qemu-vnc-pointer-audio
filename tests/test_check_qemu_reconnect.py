"""Tests for tools/check_qemu_reconnect.py against a stand-in for QEMU (fake_qemu.py).

    python3 -m unittest discover -s tests -v
"""
from __future__ import annotations

import contextlib
import glob
import io
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from typing import Any, List, Tuple
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "tools"))
import check_qemu_reconnect as checking  # noqa: E402

# The cases of the check, by their place in its list.
QUIET_RESTARTED, SOUND_RESTARTED, SOUND_GONE, ONCE_GONE, LISTENS_RESTARTED = range(5)
MARK = "<- the fault"


def processes_using(folder: str) -> List[int]:
    """The processes, by number, that were started with a path in a folder on their command line."""
    found = []
    for name in os.listdir("/proc"):
        if not name.isdigit():
            continue
        try:
            with open("/proc/%s/cmdline" % name, "rb") as line:
                command = line.read()
        except OSError:
            continue
        if folder.encode() in command:
            found.append(int(name))
    return found


def commands_to(program: bytes, port: Tuple[int, int]) -> List[int]:
    """The values a boot program sends to a port, after it has put the port's number into DX.

    They are read up to the next time the program puts something else into DX, or to its end.
    """
    start = program.find(bytes([0xBA, port[0], port[1]]))
    if start < 0:
        return []
    values = []
    at = start + 3
    while program[at] == 0xB0 and program[at + 2] == 0xEE:
        values.append(program[at + 1])
        at += 3
    return values


class BootProgram(unittest.TestCase):
    """The 512 bytes the checked QEMU starts from its disk."""

    def test_it_is_one_boot_sector_either_way(self):
        for sound in (True, False):
            with self.subTest(sound=sound):
                program = checking.boot_program(sound)
                self.assertEqual(len(program), 512)
                self.assertEqual(program[510:], b"\x55\xaa")

    def test_with_sound_it_starts_the_card_and_then_says_so(self):
        program = checking.boot_program(True)
        # The card's reset port (226h): on, then off.
        self.assertEqual(commands_to(program, (0x26, 0x02)), [1, 0])
        # Its command port (22Ch): speaker on, 22050 Hz, 8-bit sound that repeats, 4096 bytes.
        self.assertEqual(
            commands_to(program, (0x2C, 0x02)), [0xD1, 0x41, 0x56, 0x22, 0xC6, 0x00, 0xFF, 0x0F])
        self.assertEqual(commands_to(program, (0xF8, 0x03)), [ord("S")])
        self.assertLess(program.find(b"\xba\x2c\x02"), program.find(b"\xba\xf8\x03"))

    def test_without_sound_it_leaves_the_card_alone(self):
        program = checking.boot_program(False)
        self.assertEqual(commands_to(program, (0x26, 0x02)), [])
        self.assertEqual(commands_to(program, (0x2C, 0x02)), [])
        self.assertEqual(commands_to(program, (0xF8, 0x03)), [ord("Q")])

    def test_it_ends_in_a_halt_that_is_gone_back_to(self):
        for sound in (True, False):
            with self.subTest(sound=sound):
                program = checking.boot_program(sound)
                letter = program.find(b"\xba\xf8\x03")
                # mov dx; mov al, letter; out dx, al; then hlt and a jump back to the hlt.
                self.assertEqual(program[letter + 6:letter + 9], b"\xf4\xeb\xfd")
                self.assertEqual(program[letter + 9:510], bytes(510 - letter - 9))


class Verdict(unittest.TestCase):
    """How QEMU is told to wire the serial socket, and what counts as the fault."""

    def test_the_three_ways_of_wiring_the_socket(self):
        wanted = (
            (QUIET_RESTARTED, "socket,id=line,path=/x/line.sock,reconnect-ms=1000"),
            (ONCE_GONE, "socket,id=line,path=/x/line.sock"),
            (LISTENS_RESTARTED, "socket,id=line,path=/x/line.sock,server=on,wait=off"),
        )
        for case, option in wanted:
            with self.subTest(case=checking.CASES[case].text):
                made = checking.chardev_option(checking.CASES[case], "/x/line.sock")
                self.assertEqual(made, option)

    def test_a_busy_main_thread_is_the_fault_whatever_the_line_says(self):
        for case in checking.CASES:
            for connected in (True, False):
                with self.subTest(case=case.text, connected=connected):
                    self.assertTrue(checking.fault_seen(case, checking.Outcome(connected, 0.97)))

    def test_a_calm_qemu_is_faulty_only_when_it_is_not_connected_to_an_end_that_is_there(self):
        calm_and_apart = checking.Outcome(False, 0.02)
        calm_and_connected = checking.Outcome(True, 0.02)
        for number, case in enumerate(checking.CASES):
            with self.subTest(case=case.text):
                self.assertFalse(checking.fault_seen(case, calm_and_connected))
                there = number in (QUIET_RESTARTED, SOUND_RESTARTED, LISTENS_RESTARTED)
                self.assertEqual(checking.fault_seen(case, calm_and_apart), there)


@unittest.skipUnless(os.path.isdir("/proc/self/task"), "the check reads Linux's /proc")
class AgainstAPretendQemu(unittest.TestCase):
    """The whole check, run on a stand-in that behaves as a healthy or as a faulty QEMU does."""

    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix="check-")
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.qemu = os.path.join(self.folder, "qemu")
        with open(self.qemu, "w") as launcher:
            launcher.write('#!/bin/sh\nexec "%s" "%s" "$@"\n' % (
                sys.executable, os.path.join(HERE, "fake_qemu.py")))
        os.chmod(self.qemu, 0o700)
        # The check's own folders go here, so that what it leaves behind can be looked at.
        self.scratch = os.path.join(self.folder, "scratch")
        os.mkdir(self.scratch)
        self.started: List[Any] = []

    def check(self, manner: str, qemu: str = "") -> Tuple[int, List[str], str]:
        """Run the check on a stand-in of the given manner: its status, its lines, its errors."""
        really_start = subprocess.Popen

        def start(*arguments: Any, **named: Any) -> Any:
            """Start a process as asked, and remember it."""
            process = really_start(*arguments, **named)
            self.started.append(process)
            return process

        printed, errors = io.StringIO(), io.StringIO()
        quick = mock.patch.multiple(
            checking, RUN=0.05, AWAY=0.05, SETTLE=0.2, WATCH=0.3, RETURN_TIMEOUT=0.6)
        with quick, mock.patch.dict(os.environ, {"FAKE_QEMU": manner}), \
                mock.patch.object(sys, "argv", ["check", "--qemu", qemu or self.qemu]), \
                mock.patch.object(tempfile, "tempdir", self.scratch), \
                mock.patch.object(subprocess, "Popen", start), \
                contextlib.redirect_stdout(printed), contextlib.redirect_stderr(errors):
            status = checking.main()
        return status, printed.getvalue().splitlines(), errors.getvalue()

    def marked(self, lines: List[str]) -> List[int]:
        """Which of the five cases, by their place in the list, have the fault's mark."""
        cases = lines[1:6]
        self.assertEqual([line[:20] for line in cases], [case.text[:20] for case in checking.CASES])
        return [number for number, line in enumerate(cases) if MARK in line]

    def test_a_healthy_qemu_passes(self):
        status, lines, errors = self.check("")
        self.assertEqual(errors, "")
        self.assertEqual(status, 0)
        self.assertIn("a stand-in for tests", lines[0])
        self.assertEqual(self.marked(lines), [])
        self.assertEqual(
            [" not connected " in line for line in lines[1:6]], [False, False, True, True, False])
        self.assertIn("not seen", lines[6])

    def test_each_qemu_is_started_paused_so_that_its_letter_cannot_be_missed(self):
        self.check("")
        machines = [process.args for process in self.started if "--version" not in process.args]
        self.assertEqual(len(machines), len(checking.CASES))
        for arguments in machines:
            self.assertIn("-S", arguments)

    def test_the_fault_is_seen_in_the_two_cases_that_have_it_and_the_way_out_is_named(self):
        status, lines, _errors = self.check("faulty")
        self.assertEqual(status, 1)
        self.assertEqual(self.marked(lines), [SOUND_RESTARTED, SOUND_GONE])
        self.assertIn("SMOOTH_TABLET_CONNECT", " ".join(lines[6:]))

    def test_a_qemu_that_does_not_come_back_to_a_waiting_end_counts_as_faulty(self):
        status, lines, _errors = self.check("stays-away")
        self.assertEqual(status, 1)
        self.assertEqual(self.marked(lines), [QUIET_RESTARTED, SOUND_RESTARTED])

    def test_a_qemu_that_ends_at_once_cannot_be_checked_and_what_it_said_is_passed_on(self):
        # Like a real one, the stand-in has created its control socket by the time it ends.
        status, lines, errors = self.check("ends")
        self.assertEqual(status, 2)
        self.assertEqual(len(lines), 1)
        self.assertIn("QEMU ended by itself (status 1)", errors)
        self.assertIn("not a valid device model name", errors)

    def test_whatever_stops_the_check_is_status_2_and_never_the_status_of_the_fault(self):
        for error in (OSError("AF_UNIX path too long"), RuntimeError("unforeseen")):
            with self.subTest(error=error):
                with mock.patch.object(checking, "run_case", side_effect=error):
                    status, _lines, errors = self.check("")
                self.assertEqual(status, 2)
                self.assertIn(str(error), errors)
                self.assertEqual(os.listdir(self.scratch), [])

    def test_a_qemu_that_dies_on_the_way_is_cleared_up_all_the_same(self):
        really_ask = checking.Control.ask

        def ask(control: Any, command: str) -> Any:
            """Pass a command on, and end the QEMU under the check's feet at the last one."""
            if command == "query-chardev":
                self.started[-1].kill()
                self.started[-1].wait()
                time.sleep(0.1)
            return really_ask(control, command)

        with mock.patch.object(checking.Control, "ask", ask):
            status, _lines, errors = self.check("")
        self.assertEqual(status, 2)
        self.assertIn("QEMU ended by itself (status -9)", errors)
        self.assertEqual(os.listdir(self.scratch), [])

    def test_ended_from_outside_it_takes_its_qemu_and_its_folder_with_it(self):
        tool = os.path.join(HERE, "..", "tools", "check_qemu_reconnect.py")
        environment = dict(os.environ, FAKE_QEMU="faulty", TMPDIR=self.scratch)
        check = subprocess.Popen(
            [sys.executable, tool, "--qemu", self.qemu], env=environment,
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(check.wait)
        self.addCleanup(check.kill)
        deadline = time.monotonic() + 20
        while not glob.glob(os.path.join(self.scratch, "*", "control.sock")):
            self.assertLess(time.monotonic(), deadline, "the check started no QEMU")
            time.sleep(0.02)
        self.assertNotEqual(processes_using(self.scratch), [])
        check.send_signal(signal.SIGTERM)
        self.assertEqual(check.wait(20), 2)
        self.assertEqual(os.listdir(self.scratch), [])
        self.assertEqual(processes_using(self.scratch), [])

    def test_a_program_that_is_not_there_cannot_be_checked(self):
        status, lines, errors = self.check("", qemu=os.path.join(self.folder, "no-such-qemu"))
        self.assertEqual(status, 2)
        self.assertEqual(lines, [])
        self.assertIn("cannot run", errors)

    def test_nothing_is_left_behind(self):
        for manner in ("faulty", "ends"):
            with self.subTest(manner=manner):
                self.check(manner)
                self.assertEqual(os.listdir(self.scratch), [])
                self.assertGreater(len(self.started), 1)
                self.assertEqual([p.pid for p in self.started if p.poll() is None], [])


if __name__ == "__main__":
    unittest.main()
