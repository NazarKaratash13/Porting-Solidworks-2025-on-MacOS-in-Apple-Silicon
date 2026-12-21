"""Private bounded lifecycle trace using a disposable Explorer prefix."""
from pathlib import Path
import sys
import types

root = Path.cwd()
sys.path.insert(0, str(root))
path = root / 'tools/compat_lab/explorer.py'
source = path.read_text()
assert source.count('active = [False]') == 1
assert source.count('trace_active[0] = False') == 1
source = source.replace('active = [False]', 'active = [True]')
source = source.replace('trace_active[0] = False', 'trace_active[0] = True')
explorer = types.ModuleType('tools.compat_lab._shutdown_lifecycle')
explorer.__file__ = str(path)
explorer.__package__ = 'tools.compat_lab'
exec(compile(source, str(path), 'exec'), explorer.__dict__)
explorer.APIS = ('user32!GetMenuItemCount', 'user32!IsMenu', 'user32!GetSubMenu',
                 'user32!DestroyMenu', 'user32!CreateMenu', 'user32!CreatePopupMenu',
                 'user32!LoadMenuW', 'user32!LoadMenuA', 'user32!LoadMenuIndirectW',
                 'user32!LoadMenuIndirectA', 'user32!SetMenu')
explorer.CALLERS += ('user32', 'win32u', 'shell32')
raise SystemExit(explorer.main())
