# Reporting the fault to the QEMU project

The fault described under [Which side listens](../README.md#which-side-listens) is in QEMU, so the people who can
mend it are the QEMU project. This page says what that project asks of a report, how each point was met, and what is
left for the person who sends it. The report's text is [qemu-bug-report.md](qemu-bug-report.md).

**State on 15 December 2026:** the report is written and checked. It has not been sent, and it stays in this
repository until its owner decides to send it.

- [What QEMU asks, and what was done](#what-qemu-asks-and-what-was-done)
- [What was checked, and how](#what-was-checked-and-how)
- [Is it a security matter?](#is-it-a-security-matter)
- [Before sending it](#before-sending-it)
- [Sending it](#sending-it)
- [What the report does not say](#what-the-report-does-not-say)

## What QEMU asks, and what was done

From the project's page "Reporting a bug" (<https://www.qemu.org/contribute/report-a-bug/>) and the form its tracker
gives for a report, both read on 15 December 2026.

| QEMU asks | Done here |
|---|---|
| Use the form for bug reports, and fill in what applies | The report has the form's headings in the form's order, and the form's last line |
| Mark the report "confidential" when it may be a security matter | Judged not to be one: see [below](#is-it-a-security-matter). The person who sends it decides |
| Show the problem on the newest release of QEMU | Shown on 11.1.4, the newest release that day, and on 11.2.0-rc4, which was the head of QEMU's master branch that day. Both have a date: see the first point under [Before sending it](#before-sending-it) |
| Not only on a QEMU that a distribution packaged | It was first met on one (11.1.3). The two above were built from the QEMU project's own source |
| Say at the start when an AI tool helped to find the problem, and check everything it produced before sending | The report's first line says so. The checking is the list under [Before sending it](#before-sending-it) |
| At most 5 such reports a week and 10 open at a time, and answer the maintainers' questions in good time | This is one report. Answering is for the person who sends it |
| Start QEMU directly from a command line, without a program that manages it | The report's steps start QEMU themselves. The only other programs they use are `socat` and `top` |
| Send fixes to the mailing list as patches, not to the tracker | No fix is offered. The one-line experiment in the report is called a test of the explanation, not a patch |

## What was checked, and how

Everything below ran on 15 December 2026 on two builds of QEMU from the project's own source: version 11.1.4 (commit
`d82d1839`) and 11.2.0-rc4 (commit `20c0565d`). The builds and the runs are the workflow
[`qemu-upstream.yml`](../.github/workflows/qemu-upstream.yml), on machines that GitHub provides. The workflow ran
several times that day while the report was being written, with the same picture each time. The table is from the
runs made after the report's steps had their final form. The output quoted inside the report is from the run
before those, on the machine that the report names under "Host environment". "Fault" in the table means: the
connection or the migration does not finish in the time it is watched, and QEMU's main thread keeps one processor
core busy.

| Check | 11.1.4 | 11.2.0-rc4 |
|---|---|---|
| The report's steps, taken out of its page and run as they stand ([`tools/qemu_report_steps.sh`](../tools/qemu_report_steps.sh)), with QEMU's trace option added to the page's command line, three runs | Fault in both cases with sound, healthy in both without, 3 of 3 | The same, 3 of 3 |
| After each of the three faults of the socket, the report's step that ends the playback | Healthy again, 3 of 3 | Healthy again, 3 of 3 |
| The same steps once with nothing added to the command line | The same picture | The same picture |
| The same steps with the 64-bit emulator, one run | The same picture | The same picture |
| A small guest program plays the sound instead of the monitor ([`tools/qemu_fault_repro.sh`](../tools/qemu_fault_repro.sh)), five cases, three runs | Fault in the two cases where it is expected, healthy in the three others, 3 of 3 | The same, 3 of 3 |
| Both of these with KVM, where the processor runs the guest itself, one run each | The same picture | The same picture |
| This repository's first check ([`tools/check_qemu_reconnect.py`](../tools/check_qemu_reconnect.py)) | Fault seen in its two rows, healthy in its three others | The same |
| A stuck QEMU kept for 40 s more, while `strace` and `gdb` looked at it | Still not connected, main thread still at 100 % | The same |
| What its main thread does (`strace` for 2 s, `gdb` five times) | Asks the system "anything for me?" without waiting, between about 19,000 and 25,000 times a second in the runs made; 5 of 5 samples are in that call | About 18,000 times a second on one machine and 112,000 to 115,000 on another; 5 of 5 |
| QEMU's own trace points, in each run where the socket was tried with sound (6 on each build) | 2 background connections started, 2 results handed to the main loop, 1 taken | The same |
| The same for the migration with sound (5 on each build) | 1 started, 1 handed over, none taken | The same |
| The experiment: one line of QEMU changed, then both scripts again | Not run | Healthy in all 4 cases of the report's steps and all 5 of the guest program |

Also checked:

- **That nobody had reported it.** QEMU's tracker and the archive of its developers' mailing list were searched on
  15 December 2026 for the names of the parts involved. No report of this fault was found. One open report, number
  469, is about the same sound card making QEMU's window freeze; a comment under its original says why, and the
  reason given is the first link of the chain described in this report. The report names it as possibly related.
  A search that finds nothing is not proof that there is nothing: reports marked confidential cannot be seen.
- **The places in QEMU's source that the report names.** Read at both commits. The three lines the report gives by
  number are the same in both, apart from their numbers. One of the functions around them has a few lines more in
  the newer commit, which the report says.

## Is it a security matter?

QEMU asks for a confidential report when a problem may have to do with security. Its page on the subject
(`docs/system/security.rst` in QEMU's source, read at commit `20c0565d`) draws the line like this: QEMU promises
security only for the parts it marks as "secure", and only when the processor runs the guest itself (KVM). A guest
that is emulated in software is outside that promise.

What the builds printed: the list of devices of 11.2.0-rc4 (`-device help`) marks 173 of them as `secure`, and the
Sound Blaster 16 (`sb16`) is not one of them. Its list of ways to run a guest marks KVM as secure and software
emulation not. QEMU 11.1.4 prints no such marks at all.

What the fault does: one QEMU keeps one processor core busy, and a connection or a migration of that same QEMU does
not finish. It starts when the guest plays sound through this card and something outside the guest (the other end
of a socket going away, or a migration being started) happens at that time. Nothing leaves the guest and nothing
else on the machine is touched.

So the report is written to be sent as an ordinary, public one. This is a judgement, and it is the sender's to
make. Whoever is in doubt can tick "This issue is confidential" when sending: QEMU's people can make a confidential
report public later, and nobody can do the opposite.

## Before sending it

QEMU requires the person who sends a report to have checked it personally when a tool helped to write it. The
report's first line says that this was done. Make it true first:

1. **Look whether QEMU has moved on.** The report was tried on what was newest on 15 December 2026. QEMU asks for
   the newest release, so if <https://www.qemu.org/download/> shows a newer release or release candidate, put the
   two new commits into the workflow (its `matrix`), let it run, and change the versions in the report to match.
2. **Read the report** from top to bottom. Everything in it is said in the sender's name.
3. **Run its steps yourself**, once by hand: the five blocks under "Steps to reproduce", pasted one after the
   other into a shell in an empty folder, on any Linux machine that has QEMU for PCs and `socat`. Step 5 should
   show the line `filename=disconnected:` and the first thread near 100 %. Then do it again without step 3: the
   line should say `filename=unix:line.sock` and every thread should be near 0 %. Or let the script do the same
   and print what it saw:

       bash tools/qemu_report_steps.sh

   It ends with status 0 when all four of its cases went as the report says.
4. **Start the build of QEMU from source yourself** and read its result: on this repository's page on GitHub,
   "Actions", "upstream QEMU", open the newest run and choose "Re-run all jobs". (GitHub offers a "Run workflow"
   button in place of that only once the workflow's file is on the main branch.) It takes about 20 minutes. Both
   jobs should end green, and the step "The report's steps as its page gives them, three times" should show
   `fault, as the page says` for the two cases with sound and `healthy, as the page says` for the two without.
5. **Look at the places in QEMU's source** that the report names, under "Why, as far as I can tell".
6. **Search QEMU's tracker once more** for `reconnect-ms`, `sb16` and `qio_task`, in case someone reported it in
   the meantime: <https://gitlab.com/qemu-project/qemu/-/issues>.

If something is not as the report says, the report is wrong and must not be sent as it is.

## Sending it

1. The tracker is <https://gitlab.com/qemu-project/qemu/-/issues>. Sending needs an account at GitLab.
2. "New issue". Title:

       Main loop does not deliver threaded QIOTask results while sb16 plays: socket chardev reconnect and outgoing migration hang, main thread at 100 %

3. In the description, choose the form "bug", then put the whole raw text of
   [qemu-bug-report.md](qemu-bug-report.md) in its place, from the first line to the last. The last line
   (`/label ...`) has to stay: it files the report as a bug.
4. If what you did before sending differs from what the first line says, change the line to say what you did.
5. Afterwards: answer what the maintainers ask. Both scripts under `tools/` stand alone and can be pasted into an
   answer. Put the report's number into the README, under [Limits](../README.md#limits), and into the state line
   at the top of this page.

## What the report does not say

- That the explanation is certain. It is a reading of the source that an experiment agrees with. QEMU's maintainers
  may find the cause elsewhere.
- That the one-line experiment is the right repair. It makes the two operations finish. Whether it is safe for
  everything else that uses the same piece of QEMU was not looked at.
- That other sound cards, other operations or older versions have the fault. They were not tried.
- Where the fault was first met, beyond "a distribution's build of 11.1.3 with Windows 95 as the guest".
