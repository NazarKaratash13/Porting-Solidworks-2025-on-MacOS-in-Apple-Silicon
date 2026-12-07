"""One brief host stack sample after repeated fixture window timeouts."""
from pathlib import Path
import re
import subprocess as sp
import time

ROW = re.compile(rb'tick=(\d+) reply=([01]) duration_ms=(\d+) error=(\d+)')

def timeout_streak(line, previous):
    m=ROW.fullmatch(line.strip())
    if not m:
        return previous
    tick,reply,duration,error=map(int,m.groups())
    if reply or error not in (0,1460):
        return 0
    return previous+1

def capture_if_stalling(stop, log_path, run, cad, journal_alive):
    # This file is written only by our probe on a specific fixture HWND.
    streak=0
    with log_path.open('rb') as journal:
        while not stop.is_set() and cad.poll() is None and journal_alive():
            start=journal.tell()
            line=journal.readline()
            if not line.endswith(b'\n'):
                journal.seek(start)
                stop.wait(.055)
                continue
            streak=timeout_streak(line,streak)
            if streak<3:
                continue
            with (run/'pane-stall-sample.log').open('xb') as notice:
                notice.write(f'host_ns={time.clock_gettime_ns(time.CLOCK_MONOTONIC_RAW)} cad_pid={cad.pid}\n'.encode())
                notice.write(line)
                notice.flush()
                if cad.poll() is None:
                    try:
                        sp.run(['/usr/bin/sample',str(cad.pid),'1','10','-file',str(run/'pane-stall.sample.txt')],
                               stdout=notice,stderr=sp.STDOUT,timeout=6,check=False)
                    except (OSError,sp.SubprocessError) as e:
                        notice.write((type(e).__name__+'\n').encode())
            return   # At most one sample, and never a user CAD process.

if __name__ == '__main__':
    assert timeout_streak(b'tick=2 reply=0 duration_ms=101 error=1460',2)==3
    assert timeout_streak(b'tick=3 reply=1 duration_ms=1 error=0',2)==0
    assert timeout_streak(b'tick=4 reply=0 duration_ms=1 error=1400',2)==0
    assert timeout_streak(b'ready',0)==0
    print('Fixture timeout recognition passed.')
