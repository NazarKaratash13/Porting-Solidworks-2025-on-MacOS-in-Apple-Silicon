"""Starts the installed engine with this repository's launch.py, for try-speed-fixes.sh.

The installed launch.py of a release that lacks an optional module (windowscodecs.dll, kernelbase.dll) would keep the
signed one without a word, and the trial would measure nothing. Run it from the engine folder with the app's Python
and -E -s -B, with launch.py's arguments. The app is not changed.
"""
import importlib.util
import os
from pathlib import Path
import signal
import subprocess as sp
import sys

sys.dont_write_bytecode = True
engine = Path.cwd()
source = Path(__file__).resolve().parent / "launch.py"
sys.path.insert(0, str(engine))  # launch.py's neighbours come from the engine
spec = importlib.util.spec_from_file_location("launch", source)
launch = importlib.util.module_from_spec(spec)
sys.modules["launch"] = launch
# The registry gets the path of cad-open.sh, which has to be the engine's and not this checkout's.
launch.__file__ = str(engine / "launch.py")
exec(compile(source.read_text(), str(source), "exec"), launch.__dict__)

if __name__ == "__main__":
    os.umask(0o077)
    signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))
    try:
        raise SystemExit(launch.main())
    except (OSError, ValueError, RuntimeError, sp.SubprocessError) as error:
        raise SystemExit(f"SOLIDWORKS ARM64: {error}") from None
