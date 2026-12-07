"""Recognize sustained failures of a pinned fixture Afx window during opening.

QuietBusy --opening emits one timestamp followed by zero or more window rows.
A known-good response must identify an unowned main frame before any trigger.
Do not score auxiliary, stale, replaced, or ambiguous frames as stalled.
"""
from dataclasses import dataclass
import re

POLL = re.compile(r'^open-response tick=(\d+)$')
WINDOW = re.compile(
    r'^guest-window-class=Afx:\S+ bounds=\S+ guest-window pid=(\d+) tid=(\d+) '
    r'hwnd=([0-9a-fA-F]+) owner=(0+) .*responsive=([01]) error=(\d+)$'
)

@dataclass
class OpeningSamples:
    pid: int
    tick: int | None = None
    samples: list | None = None
    frame: tuple | None = None
    streak: int = 0

    def feed(self, line: str) -> dict | None:
        line = line.strip()
        poll = POLL.fullmatch(line)
        if poll:
            result = self.finish()
            tick = int(poll[1])
            if self.tick is not None and (tick <= self.tick or tick-self.tick > 2400):
                self.streak = 0
            self.tick, self.samples = tick, []
            return result
        match = WINDOW.fullmatch(line)
        if self.samples is not None and match and int(match[1]) == self.pid:
            self.samples.append((int(match[2]), int(match[3], 16), bool(int(match[5])), int(match[6])))
        return None

    def finish(self) -> dict | None:
        if self.tick is None or self.samples is None:
            return None
        rows, self.samples = self.samples, None
        if len(rows) != 1:
            self.streak = 0
            return None
        tid, hwnd, reply, error = rows[0]
        if not tid or not hwnd:
            self.streak = 0
            return None
        if reply:
            self.frame, self.streak = (tid, hwnd), 0
        elif (tid, hwnd) == self.frame and error in (0, 1460):
            self.streak += 1
        else:
            self.streak = 0
        return dict(tick_ms=self.tick, hwnd=hwnd, tid=tid, reply=reply,
                    error=error, sustained_timeout=self.streak >= 2)

def test():
    def row(hwnd='12', *, owner='0', pid=632, reply=1, error=0, kind='Afx:1:2'):
        return (f'guest-window-class={kind} bounds=0,0,20,20 guest-window pid={pid} tid=636 '
                f'hwnd={hwnd} owner={owner} active=12 focus=34 flags=0 responsive={reply} error={error}')
    def case(batches):
        tracker=OpeningSamples(632)
        results=[]
        for i,batch in enumerate(batches):
            resolved=tracker.feed(f'open-response tick={i*1100}')
            if resolved:
                results.append(resolved['sustained_timeout'])
            for item in batch:
                assert tracker.feed(item) is None
        resolved=tracker.finish()
        if resolved:
            results.append(resolved['sustained_timeout'])
        return results
    ok=row(); no=row(reply=0,error=1460)
    assert case([[ok],[no],[no],[ok]])==[False,False,True,False]
    assert case([[no],[no],[ok]])==[False,False,False]
    assert case([[ok],[no],[no,row('35')],[no],[no]])==[False,False,False,True]
    assert case([[ok],[no],[row('43',reply=0,error=1460)],[no]])==[False,False,False,False]
    assert case([[ok],[no,row(kind='#32770',owner='12')],[no,row(pid=999)]])==[False,False,True]
    assert case([[ok],[no],[row(reply=0,error=1400)],[no]])==[False,False,False,False]
    print('6 opening dispatcher cases passed.')

if __name__ == '__main__':
    test()
