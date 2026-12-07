"""Scoped to a caller-owned managed fixture. No live user PID or profile changes."""
from contextlib import contextmanager
import json
from pathlib import Path
import re
import subprocess as sp
import threading
import time

ROW = re.compile(rb'tick=(\d+) reply=([01]) duration_ms=(\d+) error=(\d+)')
PART = r'C:\FexFixtures\Control.SLDPRT'
ASSEMBLY = r'C:\FexFixtures\MyCNC_V4_2025.SLDASM'

class Detector:
    def __init__(self):
        self.healthy = False
        self.last = self.streak = self.count = 0

    def add(self, line):
        m = ROW.fullmatch(line.strip())
        if not m:
            return False
        tick, reply, _duration, error = map(int, m.groups())
        if tick <= self.last or tick-self.last > 420:
            self.healthy = False
            self.streak = 0
        self.last = tick
        if reply:
            self.healthy, self.streak = True, 0
            return False
        if error not in (0, 1460):
            self.healthy, self.streak = False, 0
            return False
        if not self.healthy:
            return False
        self.streak += 1
        if self.streak != 2 or self.count == 2:
            return False
        self.count += 1
        return True

def read_journal(stop, run, log, cad, probe):
    gate = Detector()
    with log.open('rb') as f, (run/'opening-stall-events.jsonl').open('x') as out:
        while not stop.is_set() and cad.poll() is None and probe.poll() is None:
            pos=f.tell()
            line=f.readline()
            if not line.endswith(b'\n'):
                f.seek(pos)
                stop.wait(.025)
                continue
            if not gate.add(line):
                continue
            destination = run/f'opening-stall-{gate.count}.sample.txt'
            if cad.poll() is not None:
                break
            capture = sp.Popen(['/usr/bin/sample',str(cad.pid),'1','10','-file',str(destination)],
                               stdout=sp.DEVNULL,stderr=sp.DEVNULL)
            try:
                status=capture.wait(timeout=4)
            except sp.TimeoutExpired:
                capture.kill()
                capture.wait()
                status='sampler_timeout'
            out.write(json.dumps(dict(window_reply=line.decode().strip(),
              host_sample_path=destination.name, sampler_exit=status, stack_present=destination.is_file()))+'\n')
            out.flush()

@contextmanager
def observe_open(run, prefix, cad, wine_command, guest_probe, env, part, assembly, specimen):
    run,prefix=Path(run),Path(prefix)
    resolved=run.resolve(strict=True)
    if (prefix/'dosdevices/z:').resolve()!=resolved or Path(env['WINEPREFIX']).resolve()!=prefix.resolve():
        raise RuntimeError('The launch is not a managed fixture.')
    from pathlib import PureWindowsPath
    if (PureWindowsPath(part)!=PureWindowsPath(PART) or PureWindowsPath(assembly)!=PureWindowsPath(ASSEMBLY)
        or cad.poll() is not None):
        raise RuntimeError('The control document or host process is not live.')
    cmd=wine_command(guest_probe,'process-id',part)
    r=sp.run(cmd,env=env,capture_output=True,text=True,timeout=10)
    if r.returncode or not re.fullmatch(r'[1-9][0-9]*',r.stdout.strip()):
        raise RuntimeError('The control document did not identify precisely one CAD guest process.')
    with (run/'opening-liveness.exe').open('xb') as f:
        f.write(Path(specimen).read_bytes())
    guard=run/'egp-opening-probe.allow'
    with guard.open('xb') as f:
        f.write(b'Opening window liveness. Managed fixture only.\n')
    stop=threading.Event()
    log=run/'opening-liveness.log'
    probe=watcher=None
    try:
        with log.open('xb') as f:
            probe=sp.Popen(wine_command(r'Z:\opening-liveness.exe',r.stdout.strip()),env=env,stdout=f,stderr=sp.STDOUT)
        deadline=time.monotonic()+5
        while not re.search(rb'^ready pid=\d+ tid=\d+ hwnd=[0-9a-fA-F]+\r?$',log.read_bytes(),re.M):
            if probe.poll() is not None or time.monotonic()>deadline:
                raise RuntimeError('The pinned opening liveness observer did not start.')
            time.sleep(.04)
        watcher=threading.Thread(target=read_journal,args=(stop,run,log,cad,probe),daemon=True)
        watcher.start()
        yield
    finally:
        stop.set()
        guard.unlink()
        if watcher:watcher.join(timeout=5)
        if probe and probe.poll() is None:
            try:probe.wait(timeout=1)
            except sp.TimeoutExpired:
                probe.terminate()
                try:probe.wait(timeout=2)
                except sp.TimeoutExpired:
                    probe.kill()
                    probe.wait()

if __name__ == '__main__':
    ok=lambda t: f'tick={t} reply=1 duration_ms=1 error=0'.encode()
    no=lambda t,e=1460: f'tick={t} reply=0 duration_ms=100 error={e}'.encode()
    d=Detector()
    for line,expected in [(ok(1000),False),(no(1180),False),(no(1460),True),(no(1740),False),
                           (ok(1920),False),(no(2100,1400),False),(no(2380),False),
                           (ok(2560),False),(no(2740),False),(no(3020),True),(ok(3200),False),
                           (no(3380),False),(no(3660),False)]:
        assert d.add(line)==expected
    d=Detector()
    assert [d.add(x) for x in (ok(1000),no(1600),no(1880),no(2160))] == [False]*4
    print('Opening capture gate: two distinct episodes, timeout and missing-data checks passed.')
