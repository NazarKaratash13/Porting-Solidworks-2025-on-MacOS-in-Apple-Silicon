"""Bounded private trace of menu lifecycle and selected window messages."""
from pathlib import Path
import sys
import types
root=Path.cwd();sys.path.insert(0,str(root))
path=root/'tools/compat_lab/explorer.py';source=path.read_text();lines=source.splitlines()
found=0
for i,line in enumerate(lines):
 if line.startswith('    layers = re.compile('):
  lines[i]='    layers = re.compile(rb":(?:trace|warn|fixme|err):(?:msg|macdrv):.*(?:WM_(?:INITMENU|INITMENUPOPUP|CLOSE|DESTROY|COMMAND)|QUERY_NATIVE_MENU|NATIVE_MENU_COMMAND|native_menu)")'
  found+=1
assert found==1
module=types.ModuleType('tools.compat_lab._shutdown_message_trace');module.__file__=str(path);module.__package__='tools.compat_lab'
exec(compile('\n'.join(lines)+'\n',str(path),'exec'),module.__dict__)
module.APIS=('user32!GetMenuItemCount','user32!DestroyMenu','user32!GetSubMenu')
original=module.exercise
def trace_shutdown(options,helper,active):
 run=original(options,helper,active)
 def wrapped(*arguments):
  result=run(*arguments);active[0]=True;return result
 return wrapped
module.exercise=trace_shutdown
raise SystemExit(module.main())
