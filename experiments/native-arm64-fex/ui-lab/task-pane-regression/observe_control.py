"""Probe stock pane chrome on the exact managed Control fixture without saving."""
from pathlib import Path
import json,re,subprocess as sp,time
from PIL import Image,ImageChops
FIXTURE=r'C:\FexFixtures\Control.SLDPRT'
def run_pane(run,prefix,process,wine_command,guest_probe,env,capture):
 run,prefix=Path(run),Path(prefix)
 result={'stages':[],'production_changed':False}
 guard=run/'egp-pane-toggle.allow'
 watcher=None
 owns_guard=False
 successful=0
 def guest(file,args,log,timeout=22):
  with (run/log).open('xb') as f:
   return sp.run(wine_command(file,*args),env=env,stdout=f,stderr=sp.STDOUT,timeout=timeout).returncode
 def snapshot(i):
  phase={'index':i, 'raw_ns':time.clock_gettime_ns(time.CLOCK_MONOTONIC_RAW)}
  result['stages'].append(phase)
  name=f'pane-phase-{i}'
  with (run/(name+'.log')).open('xb') as f:
   phase['capture_exit']=sp.run([str(capture),str(process.pid),'3606','2158',str(run/(name+'.png'))],
     stdout=f,stderr=sp.STDOUT,timeout=18).returncode
  if phase['capture_exit']:raise RuntimeError('Native frame capture failed.')
  phase['end_ns']=time.clock_gettime_ns(time.CLOCK_MONOTONIC_RAW)
  with Image.open(run/(name+'.png')) as im:
   rgb=im.convert('RGB')
   r,g,b=rgb.split()
   def eq(c,v):return c.point([255 if x==v else 0 for x in range(256)])
   m=ImageChops.multiply(ImageChops.multiply(eq(r,255),eq(g,0)),eq(b,255))
   phase['magenta_pixels']=m.histogram()[255]
   phase['magenta_bbox']=m.getbbox()
 try:
  assert (prefix/'dosdevices/z:').resolve()==run.resolve() and process.poll() is None
  assert Path(env['WINEPREFIX']).resolve()==prefix.resolve()
  p=sp.run(wine_command(guest_probe,'process-id',FIXTURE),env=env,capture_output=True,text=True,timeout=22)
  pid=p.stdout.strip()
  if p.returncode or not re.fullmatch(r'[1-9][0-9]*',pid):raise RuntimeError('Expected exact active Control fixture.')
  for src,name in [('FexUiTogglePaneControl.exe','pane-toggle.exe'),('FexUiPaneLayers-20261207.exe','pane-layers.exe')]:
   with (run/name).open('xb') as f:f.write((Path('/tmp')/src).read_bytes())
  with guard.open('xb') as f:owns_guard=True;f.write(b'Control fixture only\n')
  with (run/'pane-layers.jsonl').open('xb') as f:
   watcher=sp.Popen(wine_command(r'Z:\pane-layers.exe',pid,'18'),env=env,stdout=f,stderr=sp.STDOUT)
  deadline=time.monotonic()+6
  while b'guest_meta' not in (run/'pane-layers.jsonl').read_bytes():
   if watcher.poll() is not None or time.monotonic()>=deadline:raise RuntimeError('Guest layer observer not ready.')
   time.sleep(.1)
  snapshot(0)
  for i in [1,2]:
   if guest(r'Z:\pane-toggle.exe',[pid],f'pane-toggle-{i}.log'):
    raise RuntimeError(f'Task Pane command {i} not confirmed.')
   successful+=1
   time.sleep(.65)
   snapshot(i)
  result['observed']=watcher.wait(timeout=24)==0
 finally:
  if owns_guard:
   try:
    if successful==1 and process.poll() is None:
     result['fallback_toggle_exit']=guest(r'Z:\pane-toggle.exe',[pid],'pane-toggle-cleanup.log')
   finally:
    guard.unlink()
  if watcher and watcher.poll() is None:watcher.terminate();watcher.wait(timeout=8)
  result['confirmed_toggles']=successful
  (run/'pane-result.json').write_text(json.dumps(result,indent=2)+'\n')
 return result
