"""Probe stock pane chrome on the exact managed MyCNC fixture without saving."""
from pathlib import Path
import json,re,subprocess as sp,time
from PIL import Image,ImageChops
import importlib.util
import threading
def stall_observer():
    spec=importlib.util.spec_from_file_location('fixture_liveness_sample',str(Path(__file__).with_name("liveness_sample.py")))
    module=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.capture_if_stalling

FIXTURE=r'C:\FexFixtures\MyCNC_V4_2025.SLDASM'
def run_pane(run,prefix,process,wine_command,guest_probe,env,capture):
 run,prefix=Path(run),Path(prefix)
 result={'stages':[],'production_changed':False}
 guard=run/'egp-pane-toggle.allow'
 watcher=liveness=sample_thread=None
 stop=threading.Event()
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
  samples=[]
  for line in (run/'pane-layers.jsonl').read_text().splitlines()[-80:]:
   try:d=json.loads(line)
   except ValueError:continue
   if d.get('kind')=='guest' and d.get('m') and d.get('h'):samples.append(d)
  if samples:
   d=samples[-1]
   m,h=d['m'],d['h']
   x1,y1,x2,y2=max(m[0],h[0]),max(m[1],h[1]),min(m[2],h[2]),min(m[3],h[3])
   phase['pane_sample']={k:d[k] for k in ('m','p','h','t','layers')}
   if h[5] and x1<x2 and y1<y2:
    phase['owner_exit']=guest(r'Z:\pane-owner.exe',[pid,str((x1+x2)//2),str((y1+y2)//2)],f'pane-owner-{i}.log')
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
  if p.returncode or not re.fullmatch(r'[1-9][0-9]*',pid):raise RuntimeError('Expected exact active MyCNC fixture.')
  for src,name in [('FexUiToggleTaskPane-20261207.exe','pane-toggle.exe'),('FexUiPaneLayers-20261207.exe','pane-layers.exe'),('FexUiLayerOwner-20261207.exe','pane-owner.exe'),('FexUiResourcesFixture-20261207.exe','pane-resources.exe'),('FexUiTaskpaneTabs-20261207.exe','pane-tab-auth.exe'),('FexUiRedrawFixture-20261207.exe','pane-redraw.exe'),('FexUiLivenessFixture-20261207.exe','pane-liveness.exe')]:
   with (run/name).open('xb') as f:f.write((Path('/tmp')/src).read_bytes())
  with guard.open('xb') as f:owns_guard=True;f.write(b'MyCNC fixture only\n')
  with (run/'pane-layers.jsonl').open('xb') as f:
   watcher=sp.Popen(wine_command(r'Z:\pane-layers.exe',pid,'36'),env=env,stdout=f,stderr=sp.STDOUT)
  deadline=time.monotonic()+6
  while b'guest_meta' not in (run/'pane-layers.jsonl').read_bytes():
   if watcher.poll() is not None or time.monotonic()>=deadline:raise RuntimeError('Guest layer observer not ready.')
   time.sleep(.1)
  with (run/'pane-liveness.log').open('xb') as f:
   liveness=sp.Popen(wine_command(r'Z:\pane-liveness.exe',pid),env=env,stdout=f,stderr=sp.STDOUT)
  deadline=time.monotonic()+5
  while b'ready' not in (run/'pane-liveness.log').read_bytes():
   if liveness.poll() is not None or time.monotonic()>=deadline:
    raise RuntimeError('Fixture liveness probe did not start.')
   time.sleep(.1)
  sample_thread=threading.Thread(target=stall_observer(),
    args=(stop,run/'pane-liveness.log',run,process,lambda:liveness.poll() is None),daemon=True)
  sample_thread.start()
  snapshot(0)
  result['tab_inventory']=guest(r'Z:\pane-tab-auth.exe',[pid],'pane-tab-inventory.log',timeout=6)
  result['resources_messages']=guest(r'Z:\pane-resources.exe',[pid],'pane-resources.log',timeout=9)
  time.sleep(1.0)
  snapshot(1)
  if result['resources_messages']:raise RuntimeError('Resources target did not meet exact fixture geometry or input guard.')
  # First capture reveal and both closing states without GraphicsRedraw2.
  for i in [3,4]:
   if guest(r'Z:\pane-toggle.exe',[pid],f'pane-toggle-{i}.log'):
    raise RuntimeError(f'Task Pane command {i} not confirmed.')
   successful+=1
   time.sleep(.65)
   snapshot(i)
  # The explicit redraw is a separate positive control, after all acceptance
  # screenshots and both visibility transitions have already been recorded.
  result['resources_reference_messages']=guest(r'Z:\pane-resources.exe',[pid],'pane-resources-reference.log',timeout=9)
  if result['resources_reference_messages']==0:
   result['redraw_exit']=guest(r'Z:\pane-redraw.exe',[pid],'pane-redraw.log',timeout=12)
   time.sleep(1.0)
   snapshot(2)
  result['observed']=watcher.wait(timeout=42)==0
 finally:
  if owns_guard:
   try:
    if successful==1 and process.poll() is None:
     result['fallback_toggle_exit']=guest(r'Z:\pane-toggle.exe',[pid],'pane-toggle-cleanup.log')
   finally:
    guard.unlink()
  if watcher and watcher.poll() is None:watcher.terminate();watcher.wait(timeout=8)
  stop.set()
  if sample_thread:sample_thread.join(timeout=7)
  if liveness and liveness.poll() is None:liveness.terminate();liveness.wait(timeout=8)
  result['confirmed_toggles']=successful
  (run/'pane-result.json').write_text(json.dumps(result,indent=2)+'\n')
 return result
