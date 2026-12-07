"""Summarize bounded fixture window pings; timeouts are not diagnosis of deadlock."""
import json,re,sys
from pathlib import Path
ROW=re.compile(r'tick=(\d+) reply=([01]) duration_ms=(\d+) error=(\d+)')

def summarize(lines):
    last=None
    samples=misses=longest=streak=0
    elapsed=0
    readbacks=[]
    for raw in lines:
        m=ROW.fullmatch(raw.strip())
        if not m:continue
        tick,reply,duration,error=map(int,m.groups())
        if last is not None and tick < last:
            raise ValueError('guest monotonic counter regressed')
        last=tick
        samples+=1
        if reply:
            streak=0
            readbacks.append(duration)
        elif error in (0,1460):
            streak+=1
            misses+=1
            longest=max(longest,streak)
        else:
            elapsed+=1
            streak=0
    readbacks.sort()
    return dict(samples=samples,failed_pings=misses,max_consecutive_missed=longest,
                other_errors=elapsed,p95_reply_ms=readbacks[(95*len(readbacks)+99)//100-1] if readbacks else None)

if __name__=='__main__':
    if sys.argv[1:] == ['--test']:
        r=summarize([f'tick={i} reply={bool(i>=3):d} duration_ms=2 error={1460 if i<3 else 0}' for i in range(5)])
        assert r==dict(samples=5,failed_pings=3,max_consecutive_missed=3,other_errors=0,p95_reply_ms=2)
        assert summarize(['tick=2 reply=0 duration_ms=0 error=1400'])['other_errors']==1
        assert summarize([])['p95_reply_ms'] is None
        print('Timeout streak, unavailable window and empty data: passed.')
    else:
        print(json.dumps(summarize(Path(sys.argv[1]).read_text().splitlines()),indent=2))
