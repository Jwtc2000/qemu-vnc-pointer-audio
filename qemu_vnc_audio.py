#!/usr/bin/env python3
"""Relay the sound of a QEMU guest to standard output as raw audio (signed 16-bit little-endian, stereo, 44100 Hz).

It connects to a VNC display that QEMU offers on this machine's loopback address, asks only for the audio
stream (QEMU's VNC audio extension) and never requests the picture or sends keys or mouse events.

  qemu_vnc_audio.py [--port 5910] [--wait]          stream until the guest stops; --wait retries until it is up
  qemu_vnc_audio.py [--port 5910] --stats SECONDS   listen for SECONDS and print what was heard instead
"""
import argparse, os, select, socket, struct, sys, time

ENC_AUDIO = -259
RATE, CHANNELS = 44100, 2
DEADLINE = None          # set in --stats mode: stop listening at this time


def listener_gone():
    """True when whoever was reading our output (a pipe or a remote shell) has gone away."""
    p = select.poll(); p.register(1, select.POLLERR | select.POLLHUP)
    return bool(p.poll(0))


def wait_for_data(s):
    while not select.select([s], [], [], 0.25 if DEADLINE else 1.0)[0]:
        if DEADLINE and time.time() >= DEADLINE:
            raise TimeoutError
        if listener_gone():
            raise BrokenPipeError


def recvn(s, n):
    buf = bytearray()
    while len(buf) < n:
        part = s.recv(n - len(buf))
        if not part:
            raise EOFError
        buf += part
    return bytes(buf)


def skip(s, n):
    """Read and throw away n bytes without holding them all in memory."""
    while n > 0:
        part = s.recv(min(n, 65536))
        if not part:
            raise EOFError
        n -= len(part)


def connect(port):
    s = socket.create_connection(('127.0.0.1', port), timeout=10)
    ver = recvn(s, 12)
    if not ver.startswith(b'RFB 003.'):
        raise RuntimeError('not a VNC server')
    s.sendall(b'RFB 003.008\n')
    types = recvn(s, recvn(s, 1)[0])
    if 1 not in types:
        raise RuntimeError('the display asks for a password; this relay only uses the open loopback display')
    s.sendall(b'\x01')
    if struct.unpack('>I', recvn(s, 4))[0] != 0:
        raise RuntimeError('the display refused the connection')
    s.sendall(b'\x01')                                   # shared: do not disconnect anyone else
    recvn(s, 20)                                         # width, height, pixel format
    skip(s, struct.unpack('>I', recvn(s, 4))[0])         # name
    s.sendall(struct.pack('>BxHi', 2, 1, ENC_AUDIO))     # the only thing we ask for: audio
    s.sendall(struct.pack('>BBHBBI', 255, 1, 2, 3, CHANNELS, RATE))   # format: S16, stereo, 44100
    s.sendall(struct.pack('>BBH', 255, 1, 0))            # enable
    s.settimeout(None)
    return s


def messages(s):
    """Yield ('begin'|'end'|'data', bytes) for audio messages; skip everything else the server may send."""
    while True:
        wait_for_data(s)
        t = recvn(s, 1)[0]
        if t == 255:
            sub, op = struct.unpack('>BH', recvn(s, 3))
            if sub != 1:
                raise RuntimeError('unexpected server message 255/%d' % sub)
            if op == 2:
                n = struct.unpack('>I', recvn(s, 4))[0]
                if n > 16 << 20:
                    raise RuntimeError('the server announced %d bytes of sound in one message' % n)
                yield 'data', recvn(s, n)
            else:
                yield ('begin' if op == 1 else 'end'), b''
        elif t == 0:                                     # framebuffer update: only data-less acknowledgements expected
            for _ in range(struct.unpack('>xH', recvn(s, 3))[0]):
                enc = struct.unpack('>4Hi', recvn(s, 12))[4]
                if enc >= 0:
                    raise RuntimeError('the server sent picture data that was not asked for')
        elif t == 2:
            pass                                         # bell
        elif t == 3:
            skip(s, struct.unpack('>3xI', recvn(s, 7))[0])    # clipboard text
        elif t == 1:
            skip(s, 6 * struct.unpack('>xHH', recvn(s, 5))[1])    # colour map
        else:
            raise RuntimeError('unexpected server message %d' % t)


def stats(port, seconds):
    global DEADLINE
    s = connect(port)
    DEADLINE = time.time() + seconds
    nbytes = begins = 0; peak = 0; crossings = 0; last = 0; frames = 0
    gen = messages(s)
    while time.time() < DEADLINE:
        try:
            kind, data = next(gen)
        except TimeoutError:
            break
        if kind == 'begin':
            begins += 1
        elif kind == 'data':
            nbytes += len(data)
            for (l, _r) in struct.iter_unpack('<hh', data[:len(data) // 4 * 4]):
                if abs(l) > peak: peak = abs(l)
                if (l >= 0) != (last >= 0): crossings += 1
                last = l; frames += 1
    secs = frames / RATE
    print('audio starts seen: %d, sound data: %d bytes (%.2f s), peak level: %d of 32767, tone estimate: %s'
          % (begins, nbytes, secs, peak, ('%d Hz' % (crossings / 2 / secs)) if secs > 0.2 and peak > 200 else 'n/a'))


def quiet_exit():
    """Point standard output at nothing, so that Python's flush at exit cannot fail on the closed pipe."""
    try:
        os.dup2(os.open(os.devnull, os.O_WRONLY), 1)
    except OSError:
        pass


def stream(port, wait):
    out = sys.stdout.buffer
    told = False
    while True:
        if listener_gone():
            return
        try:
            s = connect(port)
        except (OSError, EOFError):
            if not wait:
                sys.exit('nothing is listening on 127.0.0.1:%d: is the VM running?' % port)
            if not told:
                sys.stderr.write('waiting for the VM to start\n'); sys.stderr.flush(); told = True
            time.sleep(2); continue
        told = False
        sys.stderr.write('connected: relaying sound\n'); sys.stderr.flush()
        try:
            for kind, data in messages(s):
                if kind == 'data':
                    out.write(data); out.flush()
        except BrokenPipeError:                          # our listener left (must come before ConnectionError, its parent)
            quiet_exit(); return
        except (EOFError, ConnectionError):
            sys.stderr.write('the VM closed the connection\n'); sys.stderr.flush()
        finally:
            s.close()
        if not wait:
            return
        time.sleep(2)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--port', type=int, default=5910)
    ap.add_argument('--wait', action='store_true')
    ap.add_argument('--stats', type=float)
    a = ap.parse_args()
    try:
        stats(a.port, a.stats) if a.stats else stream(a.port, a.wait)
    except (BrokenPipeError, KeyboardInterrupt):
        quiet_exit()
    except (RuntimeError, OSError, EOFError) as e:
        sys.exit('qemu_vnc_audio: %s' % (e or 'connection closed'))


if __name__ == "__main__":
    main()
