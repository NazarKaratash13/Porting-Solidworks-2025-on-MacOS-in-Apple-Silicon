#!/usr/bin/env python3
"""Read only opt-in WineMac trace, correlate by event identity + valid stage order."""
from __future__ import annotations
import argparse
import json
from pathlib import Path
import re
from statistics import median

LINE=re.compile(r"\bswui (enqueue|receive|rawpos_return|wmpos_begin|wmpos_end) ns=(\d+) (?:event=(\S+) )?hwnd=(\S+)")
NANO_PER_MILLI=1_000_000

def stats(values):
    values=sorted(values)
    count=len(values)
    return dict(count=count, p50_ms=median(values)/NANO_PER_MILLI if count else None,
                p95_ms=values[max(0,(95*count+99)//100-1)]/NANO_PER_MILLI if count else None)

def analyze(text):
    rows=[]
    for n,line in enumerate(text.splitlines()):
        if m:=LINE.search(line):
            rows.append((int(m[2]),n,m[1],m[3],m[4]))
    rows.sort()
    phases={}
    outstanding={}
    intervals={'enqueue_to_receive':[],'win32_receive_to_rawpos_return':[],'wm_windowposchanged_dispatch':[]}
    unmatched={'receive':0,'rawpos_return':0,'wmpos_end':0}
    cocoa_hwnds=set()
    raw_matches=[]
    wmpos_intervals=[]
    for ns,_,stage,event,hwnd in rows:
        key=event,hwnd
        if stage=='enqueue':
            phases[key]=(ns,None)
        elif stage=='receive':
            if key not in phases or phases[key][1] is not None:
                unmatched[stage]+=1
            else:
                start,_=phases[key]
                intervals['enqueue_to_receive'].append(ns-start)
                cocoa_hwnds.add(hwnd)
                phases[key]=(start,ns)
        elif stage=='rawpos_return':
            if key not in phases or phases[key][1] is None:
                unmatched[stage]+=1
            else:
                _,received=phases.pop(key)
                intervals['win32_receive_to_rawpos_return'].append(ns-received)
                raw_matches.append((hwnd,received,ns))
        elif stage=='wmpos_begin':
            outstanding.setdefault(hwnd,[]).append(ns)
        elif outstanding.get(hwnd):
            start=outstanding[hwnd].pop()
            wmpos_intervals.append((hwnd,start,ns))
        else:
            unmatched[stage]+=1
    # Require unique containment in a matched Cocoa dispatch. Do not mix
    # independent Win32 resizes or assume a Win32 child repaint is a WPF paint.
    for hwnd,start,end in wmpos_intervals:
        matches=sum(a==hwnd and lo<=start<=end<=hi for a,lo,hi in raw_matches)
        if matches==1:intervals['wm_windowposchanged_dispatch'].append(end-start)
    return dict(trace_rows=len(rows), cocoa_window_count=len(cocoa_hwnds),
                unmatched=unmatched, abandoned_or_position_unchanged=len(phases),
                timings={k:stats(v) for k,v in intervals.items()},
                caveat='Single CAD process per log. No WPF, GPU completion or image visibility is implied.')

def fake():
    trace='''swui enqueue ns=1000000 event=0x1 hwnd=0x41
swui receive ns=5000000 event=0x1 hwnd=0x41
swui wmpos_begin ns=6000000 hwnd=0x41
swui wmpos_end ns=8000000 hwnd=0x41
swui rawpos_return ns=10000000 event=0x1 hwnd=0x41
swui wmpos_begin ns=11000000 hwnd=0x41
swui wmpos_end ns=22000000 hwnd=0x41
swui enqueue ns=23000000 event=0x1 hwnd=0x41
swui receive ns=24000000 event=0x3 hwnd=0x41
swui enqueue ns=25000000 event=0x1 hwnd=0x41
swui receive ns=26000000 event=0x1 hwnd=0x41
swui rawpos_return ns=28000000 event=0x1 hwnd=0x41
'''
    r=analyze(trace)
    assert r['timings']['enqueue_to_receive']=={'count':2,'p50_ms':2.5,'p95_ms':4.0}
    assert r['timings']['wm_windowposchanged_dispatch']=={'count':1,'p50_ms':2.0,'p95_ms':2.0}
    assert r['unmatched']['receive']==1
    print('Synthetic coalescing, pointer reuse, unmatched receive and one scoped Win32 dispatch passed.')

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('log',type=Path,nargs='?')
    p.add_argument('--test',action='store_true')
    a=p.parse_args()
    if a.test:fake()
    elif a.log:print(json.dumps(analyze(a.log.read_text(errors='replace')),indent=2))
    else:p.error('supply log or --test')
if __name__=='__main__':main()
