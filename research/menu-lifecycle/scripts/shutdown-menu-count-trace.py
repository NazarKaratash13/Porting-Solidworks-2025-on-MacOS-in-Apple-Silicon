"""Private diagnostic harness. Runs only in the Explorer's cloned prefix."""
import importlib
from pathlib import Path
import subprocess
import sys
import types

root = Path.cwd()
sys.path.insert(0, str(root))
version, *args = sys.argv[1:]
if version == 'baseline':
    source = subprocess.check_output(['git', 'show', 'v0.7.5.06:tools/compat_lab/explorer.py'], text=True)
    explorer = types.ModuleType('tools.compat_lab._shutdown_baseline')
    explorer.__file__ = str(root / 'tools/compat_lab/explorer.py')
    explorer.__package__ = 'tools.compat_lab'
    exec(compile(source, explorer.__file__, 'exec'), explorer.__dict__)
elif version == 'candidate':
    explorer = importlib.import_module('tools.compat_lab.explorer')
else:
    raise SystemExit('unknown version')
explorer.APIS = ('user32!GetMenuItemCount', 'user32!IsMenu', 'user32!GetSubMenu', 'user32!DestroyMenu', 'user32!GetMenu')
original = explorer.exercise

def trace_shutdown(options, helper, active):
    run = original(options, helper, active)
    def wrapped(*arguments):
        result = run(*arguments)
        active[0] = True
        return result
    return wrapped

explorer.exercise = trace_shutdown
sys.argv = [sys.argv[0], *args]
raise SystemExit(explorer.main())
