"""Share the active owner's X11 monitor with one Unix-only RFB connection."""
from contextlib import contextmanager
import os
from pathlib import Path
import selectors
import socket
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory
import time


def loginctl(*args):
    return subprocess.check_output(['/usr/bin/loginctl', *args], text=True, timeout=4).strip()


def owner_seat():
    seat = loginctl('show-seat', 'seat0', '-p', 'ActiveSession', '--value')
    if not seat:
        raise ValueError('No active graphical user session.')
    info = loginctl('show-session', seat, '-p', 'User', '-p', 'Class', '-p', 'Type', '-p', 'Display')
    fields = dict(line.split('=', 1) for line in info.splitlines())
    if fields != {'User': str(os.getuid()), 'Class': 'user', 'Type': 'x11', 'Display': ':0'}:
        raise ValueError('The monitor is unavailable.')
    return seat


@contextmanager
def monitor_socket():
    seat = owner_seat()
    runtime = Path('/run/user') / str(os.getuid())
    prefix = 'webos-monitor-'
    os.umask(0o077)
    with TemporaryDirectory(dir=runtime, prefix=prefix) as folder:
        path = Path(folder) / 'rfb.sock'
        environment = dict(os.environ, DISPLAY=':0', XAUTHORITY=str(Path.home()/'.Xauthority'))
        command = (
            '/usr/bin/X0tigervnc', '-display', ':0',
            '-rfbport', '-1', '-rfbunixpath', str(path), '-rfbunixmode', '0600',
            '-localhost', '-SecurityTypes', 'None', '-AcceptCutText=0', '-SendCutText=0',
            '-NeverShared', '-DisconnectClients=0',
        )
        process = subprocess.Popen(command, env=environment, stdin=subprocess.DEVNULL,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            for _ in range(30):
                if path.is_socket():
                    break
                if process.poll() is not None:
                    raise RuntimeError('The monitor process exited.')
                time.sleep(.1)
            status = path.lstat()
            if status.st_uid != os.getuid() or not stat.S_ISSOCK(status.st_mode) or stat.S_IMODE(status.st_mode) != 0o600:
                raise ValueError('Expected the private monitor socket.')
            yield seat, path
        finally:
            try:
                process.terminate()
            except ProcessLookupError:
                pass
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


def relay():
    with monitor_socket() as (seat, path), socket.socket(socket.AF_UNIX) as upstream, selectors.DefaultSelector() as ready:
        upstream.connect(str(path))
        ready.register(sys.stdin.buffer, selectors.EVENT_READ)
        ready.register(upstream, selectors.EVENT_READ)
        next_check = time.monotonic() + 2
        while True:
            if time.monotonic() >= next_check:
                if owner_seat() != seat:
                    return
                next_check = time.monotonic() + 2
            for key, _ in ready.select(max(0, next_check - time.monotonic())):
                if key.fileobj is upstream:
                    chunk = upstream.recv(65536)
                    if not chunk:
                        return
                    sys.stdout.buffer.write(chunk)
                    sys.stdout.buffer.flush()
                else:
                    chunk = os.read(sys.stdin.fileno(), 65536)
                    if not chunk:
                        return
                    upstream.sendall(chunk)


if __name__ == '__main__':
    relay()
