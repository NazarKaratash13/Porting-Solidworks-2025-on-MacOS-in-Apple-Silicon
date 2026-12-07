"""Measure whether a pane appears before an explicit redraw on matched screenshots."""
import argparse
import json
from pathlib import Path
from PIL import Image, ImageChops

ROI=(3325,400,3520,1900)

def diff(a,b):
    if a.size!=b.size:
        raise ValueError('incompatible captures')
    r,g,bb=ImageChops.difference(a,b).split()
    union=ImageChops.lighter(ImageChops.lighter(r,g),bb)
    return sum(union.histogram()[1:])

def measure(frames):
    if len(frames)!=5:
        raise ValueError('capture closed, open, forced redraw, hidden, and restored')
    close, opened, reference, hidden, visible=frames
    solid=close.width*close.height
    result=dict(pixels=solid, open_vs_reference=diff(opened,reference),
                reference_vs_closed=diff(reference,close), open_vs_closed=diff(opened,close),
                hidden_vs_closed=diff(hidden,close), visible_collapsed_vs_closed=diff(visible,close))
    # If the forced-redraw reference never rendered panel contents, this is invalid, not a pass.
    result['positive_reference']=result['reference_vs_closed']>solid*.4
    result['open_matches_reference']=result['positive_reference'] and result['open_vs_reference']<=solid*.02
    result['restores_3d_after_close']=result['hidden_vs_closed']<=solid*.02 and result['visible_collapsed_vs_closed']<=solid*.02
    return result

def run(root):
    r=[]
    for i in range(5):
        with Image.open(root/f'pane-phase-{i}.png') as im:
            if im.size!=(3606,2158):raise ValueError('known capture format required')
            r.append(im.convert('RGB').crop(ROI))
    return measure(r)

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run',nargs='?',type=Path)
    parser.add_argument('--test',action='store_true')
    a=parser.parse_args()
    if a.test:
        bg=Image.new('RGB',(20,20),(200,210,220))
        pane=Image.new('RGB',(20,20),(250,250,250))
        assert not measure([bg,bg,bg,bg,bg])['open_matches_reference']
        out=measure([bg,bg,pane,bg,bg])
        assert out['positive_reference'] and not out['open_matches_reference']
        out=measure([bg,pane,pane,bg,bg])
        assert out['open_matches_reference'] and out['restores_3d_after_close']
        assert not measure([bg,pane,pane,pane,bg])['restores_3d_after_close']
        print('Positive reference, stale opening, repaired opening and stale closing: 4 passed.')
        return
    if not a.run:
        parser.error('specify a path or --test')
    print(json.dumps(run(a.run),indent=2))
if __name__=='__main__':main()
