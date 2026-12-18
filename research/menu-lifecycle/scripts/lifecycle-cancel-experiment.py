"""Private cancellation experiment in a cloned QA prefix; not release verification."""
import argparse
import json
from pathlib import Path
import runpy
import shutil
import sys
import time

root=Path.cwd();sys.path.insert(0,str(root))
helper=runpy.run_path(str(root/'experiments/native-arm64-fex/ui-lab/CADNativeUI/run_pm_api_trace.py'))
parser=argparse.ArgumentParser();parser.add_argument('--lab',type=Path,required=True);parser.add_argument('--runtime',type=Path,required=True);parser.add_argument('--app',type=Path,required=True);parser.add_argument('--out',type=Path,required=True);args=parser.parse_args()
for key,value in {'qa_checkout':root,'pe_compiler':None,'trace':False,'graphics':'maximum','action':'cancel','overlay':None,'resource_monitor_stall':False,'host_capture':None}.items():setattr(args,key,value)

def exercise(bridge,model,out,work,mark,host_pid,wine,env):
    app=bridge.application
    path=model.call('GetPathName',timeout=10)
    model.call('SetSaveFlag',timeout=10)
    if not model.call('GetSaveFlag',timeout=10):raise RuntimeError('The test document did not become dirty')
    state=bridge.request('windows',10,children=True);frame=state.get('frame');pid=state.get('pid')
    if not frame or not pid:raise RuntimeError('The isolated frame is unavailable')
    mark('cancel-before-close')
    bridge.request('window_command',10,hwnd=frame,action='close')
    deadline=time.monotonic()+35;dialog=None
    while time.monotonic()<deadline:
        state=bridge.request('windows',10,children=True)
        candidates=[]
        for window in state.get('windows',[]):
            if window.get('pid')!=pid or not window.get('dialog') or not window.get('visible'):continue
            buttons=[x for x in window.get('controls',[]) if x.get('id')==2 and x.get('visible') and x.get('enabled') and x.get('class','').lower()=='button' and x.get('text','').replace('&','').strip().casefold() in {'cancel','отмена','скасувати'}]
            if buttons:candidates.append((window,buttons))
        if len(candidates)==1 and len(candidates[0][1])==1:
            dialog=candidates[0][0];break
        if len(candidates)>1:raise RuntimeError('More than one eligible cancel dialog')
        time.sleep(.25)
    if not dialog:raise RuntimeError('No unambiguous Win32 cancel dialog appeared')
    (out/'cancel-dialog.json').write_text(json.dumps(dialog,ensure_ascii=False,indent=2)+'\n')
    mark('cancel-dialog-observed')
    bridge.request('window_command',10,hwnd=dialog['hwnd'],action='click',control_id=2)
    deadline=time.monotonic()+20
    while time.monotonic()<deadline:
        state=bridge.request('windows',10,children=False)
        if state.get('frame_enabled') and not any(w.get('hwnd')==dialog['hwnd'] and w.get('visible') for w in state.get('windows',[])):break
        time.sleep(.25)
    else:raise RuntimeError('The cancel dialog did not close or the frame remains disabled')
    mark('cancel-dialog-dismissed')
    if model.call('GetPathName',timeout=10).casefold()!=path.casefold() or not model.call('GetSaveFlag',timeout=10):
        raise RuntimeError('The dirty document did not survive cancelled exit')
    # Save only the disposable copy so the normal harness can close it without a second prompt.
    saved,errors,warnings=model.call('Save3',1,None,None,timeout=30)
    if not saved or errors:raise RuntimeError(f'Saving the disposable test copy failed: {errors}, {warnings}')
    mark('cancel-document-saved')
    return {'scenario':'cancel_exit','dialog_action':'win32_posted_command', 'dirty_document_survived':True,
            'saved_disposable_copy':True,'warnings':warnings,
            'limitations':['Diagnostic posted control notification; no physical-input or native menu assertion.']}

raise SystemExit(helper['run'](args,exercise=exercise,report_name='session.json'))
